"""Allocation runs: splitting a short stockpile across relief ops.

When available stock covers every outstanding demand, allocation is
trivial. The interesting case is shortage, and there the split must
be exact, explainable and reproducible: each operation's claim is
its outstanding pieces times its priority, shares are proportional
to claims, whole pieces are dealt by largest remainder with ties
broken by operation code, and no operation receives more than it
still needs -- pieces freed by a capped claim are redistributed
among the rest by the same rule. The allocated total always equals
``min(available, total outstanding)`` to the piece; nothing is
rounded into existence or quietly dropped.

A run reserves stock and marks demands allocated immediately, so a
second run sees the reduced position. Dispatch (by a different
operator than the run's creator) converts reservation to movement;
cancellation releases both sides exactly.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    audit,
    create_row,
    date_text,
    fetch_coded,
    insert_child_row,
    item_row,
    parse_day,
    stamp,
)
from linenloop.defence_relief import ALLOCATABLE_STATUSES
from linenloop.defence_stockpiles import fetch_stockpile, stockpile_line
from linenloop.errors import StateError

_SELECT = (
    "SELECT x.*, s.code AS stockpile_code, i.code AS item_code"
    " FROM defence_allocations x"
    " JOIN defence_stockpiles s ON s.id = x.stockpile_id"
    " JOIN items i ON i.id = x.item_id"
)


def split_exact(available: int, claims: list[tuple[str, int, int]]) -> dict[str, int]:
    """Split ``available`` pieces across (code, outstanding, weight).

    Proportional to outstanding-times-weight, capped at outstanding,
    largest-remainder for the indivisible pieces, ties by code so
    the same inputs always produce the same split.
    """
    result: dict[str, int] = {code: 0 for code, _, _ in claims}
    active = [(code, out, weight) for code, out, weight in claims if out > 0]
    remaining = min(available, sum(out for _, out, _ in active))
    while remaining > 0 and active:
        total_claim = sum(out * weight for _, out, weight in active)
        shares = {code: (remaining * out * weight) // total_claim for code, out, weight in active}
        capped = [(code, out, weight) for code, out, weight in active if shares[code] >= out]
        if capped:
            # A capped claim takes its full outstanding and leaves;
            # the freed pieces redistribute among the rest next pass.
            for code, out, _weight in capped:
                result[code] = out
                remaining -= out
            capped_codes = {code for code, _, _ in capped}
            active = [c for c in active if c[0] not in capped_codes]
            continue
        remainders = {
            code: (remaining * out * weight) % total_claim for code, out, weight in active
        }
        leftover = remaining - sum(shares.values())
        order = sorted(active, key=lambda c: (-remainders[c[0]], c[0]))
        for code, _out, _weight in order[:leftover]:
            shares[code] += 1
        for code, share in shares.items():
            result[code] = share
        remaining = 0
    return result


@mutation
def run_allocation(
    db: Database, actor: str, code: str, stockpile_code: str, item_code: str, on: str
) -> Row:
    """Allocate one item from one stockpile across competing demands."""
    code = v.require_code(code, "allocation code")
    stockpile = fetch_stockpile(db, stockpile_code)
    item = item_row(db, item_code)
    line = stockpile_line(db, int(stockpile["id"]), int(item["id"]))
    if line is None:
        raise StateError(f"stockpile {stockpile_code} carries no {item_code}")
    available = int(line["on_hand"]) - int(line["reserved"])
    if available <= 0:
        raise StateError(
            f"no {item_code} available at {stockpile_code}"
            f" ({line['on_hand']} on hand, {line['reserved']} reserved)"
        )
    demands = db.query(
        "SELECT d.id AS demand_id, d.needed, d.allocated, o.id AS op_id,"
        " o.code AS op_code, o.priority FROM defence_relief_demands d"
        " JOIN defence_relief_ops o ON o.id = d.op_id"
        " WHERE d.item_id = ? AND o.status IN (?, ?)"
        " AND d.needed > d.allocated ORDER BY o.code",
        (item["id"], *ALLOCATABLE_STATUSES),
    )
    if not demands:
        raise StateError(f"no mobilising or active relief operation needs {item_code}")
    claims = [
        (str(d["op_code"]), int(d["needed"]) - int(d["allocated"]), int(d["priority"]))
        for d in demands
    ]
    split = split_exact(available, claims)
    total = sum(split.values())
    allocation_id = create_row(
        db,
        actor,
        "defence_allocations",
        "defence_allocation",
        "allocation",
        {
            "code": code,
            "stockpile_id": stockpile["id"],
            "item_id": item["id"],
            "on_date": date_text(parse_day(on, "allocation date")),
            "available": available,
            "total_allocated": total,
            "status": "reserved",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "stockpile": stockpile_code, "item": item_code, "pieces": total},
    )
    for demand in demands:
        allocated = split[str(demand["op_code"])]
        insert_child_row(
            db,
            "defence_allocation_lines",
            {
                "allocation_id": allocation_id,
                "op_id": demand["op_id"],
                "requested": int(demand["needed"]) - int(demand["allocated"]),
                "weight": int(demand["priority"]),
                "allocated": allocated,
            },
        )
        if allocated:
            db.execute(
                "UPDATE defence_relief_demands SET allocated = allocated + ? WHERE id = ?",
                (allocated, demand["demand_id"]),
            )
    db.execute(
        "UPDATE defence_stockpile_lines SET reserved = reserved + ? WHERE id = ?",
        (total, line["id"]),
    )
    return get_allocation(db, code)


def get_allocation(db: Database, code: str) -> Row:
    allocation = fetch_coded(db, _SELECT, code, "allocation")
    allocation["lines"] = db.query(
        "SELECT l.*, o.code AS op_code FROM defence_allocation_lines l"
        " JOIN defence_relief_ops o ON o.id = l.op_id"
        " WHERE l.allocation_id = ? ORDER BY o.code",
        (allocation["id"],),
    )
    allocation["shortfall_pieces"] = sum(
        int(line["requested"]) - int(line["allocated"]) for line in allocation["lines"]
    )
    allocation["has_shortfall"] = allocation["shortfall_pieces"] > 0
    return allocation


def _reserved_allocation(db: Database, code: str, verb: str) -> Row:
    allocation = get_allocation(db, code)
    if allocation["status"] != "reserved":
        raise StateError(f"allocation {code} is {allocation['status']}; cannot {verb} it")
    return allocation


def _demand_id(db: Database, op_id: int, item_id: int) -> int:
    row = db.query_one(
        "SELECT id FROM defence_relief_demands WHERE op_id = ? AND item_id = ?",
        (op_id, item_id),
    )
    if row is None:  # pragma: no cover - allocation lines imply the demand
        raise StateError("allocation line has no matching relief demand")
    return int(row["id"])


@mutation
def dispatch_allocation(db: Database, actor: str, code: str, on: str) -> Row:
    """Dispatch a reserved allocation: stock out, demands delivered.

    Segregated from the run's creator, like settlement finalisation:
    the operator who decided the split does not also ship it.
    """
    allocation = _reserved_allocation(db, code, "dispatch")
    if actor == allocation["created_by"]:
        raise StateError(f"allocation {code} was run by {actor}; dispatch needs another operator")
    dispatched_on = parse_day(on, "dispatched on")
    if dispatched_on < parse_day(str(allocation["on_date"]), "allocation date"):
        raise StateError("dispatch date is before the allocation date")
    line = stockpile_line(db, int(allocation["stockpile_id"]), int(allocation["item_id"]))
    if line is None:  # pragma: no cover - run required the line
        raise StateError("stockpile line vanished under a reserved allocation")
    total = int(allocation["total_allocated"])
    db.execute(
        "UPDATE defence_stockpile_lines SET on_hand = on_hand - ?,"
        " reserved = reserved - ? WHERE id = ?",
        (total, total, line["id"]),
    )
    insert_child_row(
        db,
        "defence_stockpile_movements",
        {
            "stockpile_id": allocation["stockpile_id"],
            "item_id": allocation["item_id"],
            "kind": "issue",
            "quantity": total,
            "on_date": date_text(dispatched_on),
            "reference": code,
            "actor": actor,
            "created_at": stamp(),
        },
    )
    for alloc_line in allocation["lines"]:
        if int(alloc_line["allocated"]):
            db.execute(
                "UPDATE defence_relief_demands SET delivered = delivered + ? WHERE id = ?",
                (
                    alloc_line["allocated"],
                    _demand_id(db, int(alloc_line["op_id"]), int(allocation["item_id"])),
                ),
            )
    db.execute(
        "UPDATE defence_allocations SET status = 'dispatched', dispatched_on = ? WHERE id = ?",
        (date_text(dispatched_on), allocation["id"]),
    )
    audit(
        db,
        actor,
        "defence_allocation.dispatch",
        "defence_allocation",
        int(allocation["id"]),
        {"code": code, "pieces": total},
    )
    return get_allocation(db, code)


@mutation
def cancel_allocation(db: Database, actor: str, code: str) -> Row:
    """Cancel a reserved allocation, releasing both sides exactly."""
    allocation = _reserved_allocation(db, code, "cancel")
    line = stockpile_line(db, int(allocation["stockpile_id"]), int(allocation["item_id"]))
    if line is None:  # pragma: no cover - run required the line
        raise StateError("stockpile line vanished under a reserved allocation")
    total = int(allocation["total_allocated"])
    db.execute(
        "UPDATE defence_stockpile_lines SET reserved = reserved - ? WHERE id = ?",
        (total, line["id"]),
    )
    for alloc_line in allocation["lines"]:
        if int(alloc_line["allocated"]):
            db.execute(
                "UPDATE defence_relief_demands SET allocated = allocated - ? WHERE id = ?",
                (
                    alloc_line["allocated"],
                    _demand_id(db, int(alloc_line["op_id"]), int(allocation["item_id"])),
                ),
            )
    db.execute(
        "UPDATE defence_allocations SET status = 'cancelled' WHERE id = ?",
        (allocation["id"],),
    )
    audit(
        db,
        actor,
        "defence_allocation.cancel",
        "defence_allocation",
        int(allocation["id"]),
        {"code": code, "pieces": total},
    )
    return get_allocation(db, code)
