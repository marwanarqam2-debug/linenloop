"""Relief stockpiles: target depth, on-hand, reserved, movements.

A stockpile is linen held against the day it is needed, so its
accounting separates three numbers operators routinely conflate:
the target depth, what is physically on hand, and what allocation
runs have reserved for named relief operations. Available stock is
on-hand minus reserved, and no movement may drive it negative or
push total on-hand past the building's capacity. Every movement
lands in the ledger with its reference, so the on-hand figure can
always be re-derived rather than trusted.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    MOVEMENT_KINDS,
    STOCKPILE_KINDS,
    audit,
    create_row,
    date_text,
    fetch_coded,
    insert_child_row,
    item_row,
    parse_day,
    ratio_bps,
    require_cents,
    require_pieces,
    stamp,
)
from linenloop.errors import StateError

_SELECT = "SELECT x.* FROM defence_stockpiles x"


@mutation
def add_stockpile(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    location: str,
    capacity_pieces: int,
) -> Row:
    """Register a stockpile with a hard physical capacity."""
    code = v.require_code(code, "stockpile code")
    create_row(
        db,
        actor,
        "defence_stockpiles",
        "defence_stockpile",
        "stockpile",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "kind": v.require_choice(kind, STOCKPILE_KINDS, "stockpile kind"),
            "location": v.require_text(location, "location"),
            "capacity_pieces": require_pieces(capacity_pieces, "capacity pieces", 1),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": kind.strip().lower()},
    )
    return get_stockpile(db, code)


def fetch_stockpile(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "stockpile")


def stockpile_line(db: Database, stockpile_id: int, item_id: int) -> Row | None:
    return db.query_one(
        "SELECT * FROM defence_stockpile_lines WHERE stockpile_id = ? AND item_id = ?",
        (stockpile_id, item_id),
    )


def get_stockpile(db: Database, code: str) -> Row:
    stockpile = fetch_stockpile(db, code)
    lines = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_stockpile_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.stockpile_id = ?"
        " ORDER BY i.code",
        (stockpile["id"],),
    )
    for line in lines:
        line["available"] = int(line["on_hand"]) - int(line["reserved"])
        line["shortfall"] = max(0, int(line["target_pieces"]) - int(line["on_hand"]))
        line["fill_bps"] = ratio_bps(
            min(int(line["on_hand"]), int(line["target_pieces"])),
            int(line["target_pieces"]),
        )
        line["value_cents"] = int(line["on_hand"]) * int(line["unit_cost_cents"])
    stockpile["lines"] = lines
    stockpile["on_hand_pieces"] = sum(int(line["on_hand"]) for line in lines)
    stockpile["reserved_pieces"] = sum(int(line["reserved"]) for line in lines)
    stockpile["target_pieces"] = sum(int(line["target_pieces"]) for line in lines)
    stockpile["shortfall_pieces"] = sum(int(line["shortfall"]) for line in lines)
    stockpile["value_cents"] = sum(int(line["value_cents"]) for line in lines)
    stockpile["fill_bps"] = ratio_bps(
        sum(min(int(x["on_hand"]), int(x["target_pieces"])) for x in lines),
        stockpile["target_pieces"],
    )
    return stockpile


@mutation
def set_stockpile_line(
    db: Database,
    actor: str,
    stockpile_code: str,
    item_code: str,
    target_pieces: int,
    unit_cost_cents: int = 0,
) -> Row:
    """Set (or revise) one item's target depth and unit cost.

    Revising a target never moves stock: on-hand and reserved carry
    over, so a target cut cannot quietly un-reserve pieces an
    allocation run has promised to a relief operation.
    """
    stockpile = fetch_stockpile(db, stockpile_code)
    item = item_row(db, item_code)
    target = require_pieces(target_pieces, "target pieces")
    cost = require_cents(unit_cost_cents, "unit cost")
    existing = stockpile_line(db, int(stockpile["id"]), int(item["id"]))
    if existing is None:
        insert_child_row(
            db,
            "defence_stockpile_lines",
            {
                "stockpile_id": stockpile["id"],
                "item_id": item["id"],
                "target_pieces": target,
                "unit_cost_cents": cost,
            },
        )
    else:
        db.execute(
            "UPDATE defence_stockpile_lines SET target_pieces = ?,"
            " unit_cost_cents = ? WHERE id = ?",
            (target, cost, existing["id"]),
        )
    audit(
        db,
        actor,
        "defence_stockpile.line_set",
        "defence_stockpile",
        int(stockpile["id"]),
        {"code": stockpile_code, "item": item_code, "target_pieces": target},
    )
    return get_stockpile(db, stockpile_code)


@mutation
def record_movement(
    db: Database,
    actor: str,
    stockpile_code: str,
    item_code: str,
    kind: str,
    quantity: int,
    on: str,
    reference: str = "",
) -> Row:
    """Move stock in or out, guarded by capacity and availability.

    Receipts and returns add to on-hand but may not exceed the
    building's capacity across all items; issues and write-offs
    draw only on available stock, so pieces reserved for a relief
    operation cannot be issued out from under it.
    """
    stockpile = get_stockpile(db, stockpile_code)
    item = item_row(db, item_code)
    kind = v.require_choice(kind, MOVEMENT_KINDS, "movement kind")
    quantity = require_pieces(quantity, "quantity", 1)
    on_date = parse_day(on, "movement date")
    line = stockpile_line(db, int(stockpile["id"]), int(item["id"]))
    if line is None:
        raise StateError(f"stockpile {stockpile_code} carries no {item_code}; set a line first")
    if kind in ("receipt", "return"):
        if int(stockpile["on_hand_pieces"]) + quantity > int(stockpile["capacity_pieces"]):
            raise StateError(
                f"stockpile {stockpile_code} holds {stockpile['on_hand_pieces']} of"
                f" {stockpile['capacity_pieces']} pieces; {quantity} more will not fit"
            )
        delta = quantity
    else:
        available = int(line["on_hand"]) - int(line["reserved"])
        if quantity > available:
            raise StateError(
                f"only {available} of {item_code} available at {stockpile_code}"
                f" ({line['reserved']} reserved); cannot {kind} {quantity}"
            )
        delta = -quantity
    db.execute(
        "UPDATE defence_stockpile_lines SET on_hand = on_hand + ? WHERE id = ?",
        (delta, line["id"]),
    )
    insert_child_row(
        db,
        "defence_stockpile_movements",
        {
            "stockpile_id": stockpile["id"],
            "item_id": item["id"],
            "kind": kind,
            "quantity": quantity,
            "on_date": date_text(on_date),
            "reference": v.optional_text(reference, "reference"),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "defence_stockpile.movement",
        "defence_stockpile",
        int(stockpile["id"]),
        {"code": stockpile_code, "item": item_code, "kind": kind, "quantity": quantity},
    )
    return get_stockpile(db, stockpile_code)
