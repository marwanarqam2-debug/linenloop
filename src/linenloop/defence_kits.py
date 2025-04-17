"""Deployment kits and the deployments that draw on them.

A kit states linen per person plus a spare allowance in basis
points; quoting it for a headcount rounds each line up, so spares
never shrink below the stated allowance through rounding. A
deployment snapshots the quote -- required pieces, wash price and
replacement value per line -- at creation, so later contract
re-pricing cannot move a deployment already in the field. Issue
and return are graded per line: every issued piece must come back
good, damaged or lost before the deployment may close, damaged
pieces charge a stated share of replacement, lost pieces charge it
in full, and each late day adds the contract urgency surcharge on
the wash value, capped at the wash value itself.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    audit,
    ceil_div,
    create_row,
    fetch_coded,
    insert_child_row,
    item_row,
    refuse_duplicate_line,
    require_bps,
    require_contract_line,
    require_pieces,
    stamp,
)
from linenloop.defence_contracts import fetch_contract
from linenloop.defence_units import require_active_unit
from linenloop.errors import StateError

KIT_SELECT = (
    "SELECT x.*, u.code AS unit_code, c.code AS contract_code"
    " FROM defence_kits x JOIN defence_units u ON u.id = x.unit_id"
    " JOIN defence_contracts c ON c.id = x.contract_id"
)


@mutation
def add_kit(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    name: str,
    spare_bps: int = 0,
) -> Row:
    """Define a kit on a live contract; its unit follows the contract."""
    code = v.require_code(code, "kit code")
    contract = fetch_contract(db, contract_code)
    if contract["status"] in ("expired", "terminated"):
        raise StateError(f"contract {contract_code} is {contract['status']}; kits need a live one")
    require_active_unit(db, str(contract["unit_code"]))
    create_row(
        db,
        actor,
        "defence_kits",
        "defence_kit",
        "kit",
        {
            "code": code,
            "contract_id": contract["id"],
            "unit_id": contract["unit_id"],
            "name": v.require_text(name, "name"),
            "spare_bps": require_bps(spare_bps, "spare basis points", 50_000),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "contract": contract_code},
    )
    return get_kit(db, code)


def get_kit(db: Database, code: str) -> Row:
    kit = fetch_coded(db, KIT_SELECT, code, "kit")
    kit["lines"] = _kit_lines(db, int(kit["id"]))
    return kit


def _kit_lines(db: Database, kit_id: int) -> list[Row]:
    return db.query(
        "SELECT l.*, i.code AS item_code FROM defence_kit_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.kit_id = ? ORDER BY i.code",
        (kit_id,),
    )


@mutation
def add_kit_line(
    db: Database, actor: str, kit_code: str, item_code: str, qty_per_person: int
) -> Row:
    """Add a per-person line; the item must be priced on the contract."""
    kit = fetch_coded(db, KIT_SELECT, kit_code, "kit")
    item = item_row(db, item_code)
    contract = fetch_contract(db, str(kit["contract_code"]))
    require_contract_line(db, contract, item)
    refuse_duplicate_line(db, "defence_kit_lines", "kit_id", int(kit["id"]), int(item["id"]))
    insert_child_row(
        db,
        "defence_kit_lines",
        {
            "kit_id": kit["id"],
            "item_id": item["id"],
            "qty_per_person": require_pieces(qty_per_person, "quantity per person", 1),
        },
    )
    audit(
        db,
        actor,
        "defence_kit.line_add",
        "defence_kit",
        int(kit["id"]),
        {"code": kit_code, "item": item_code},
    )
    return get_kit(db, kit_code)


def quote_kit(db: Database, kit_code: str, personnel: int) -> dict[str, object]:
    """Exact kit requirement for a headcount, spares rounded up."""
    personnel = require_pieces(personnel, "personnel", 1)
    kit = fetch_coded(db, KIT_SELECT, kit_code, "kit")
    contract = fetch_contract(db, str(kit["contract_code"]))
    lines: list[Row] = []
    for line in _kit_lines(db, int(kit["id"])):
        priced = require_contract_line(
            db, contract, {"id": line["item_id"], "code": line["item_code"]}
        )
        required = ceil_div(
            personnel * int(line["qty_per_person"]) * (10_000 + int(kit["spare_bps"])), 10_000
        )
        lines.append(
            {
                "item_code": line["item_code"],
                "item_id": line["item_id"],
                "qty_per_person": line["qty_per_person"],
                "required_qty": required,
                "unit_price_cents": priced["unit_price_cents"],
                "replacement_cents": priced["replacement_cents"],
                "wash_cents": required * int(priced["unit_price_cents"]),
                "replacement_total_cents": required * int(priced["replacement_cents"]),
            }
        )
    if not lines:
        raise StateError(f"kit {kit_code} has no lines; add lines before quoting")
    return {
        "kit_code": kit_code,
        "unit_code": kit["unit_code"],
        "contract_code": kit["contract_code"],
        "personnel": personnel,
        "spare_bps": kit["spare_bps"],
        "lines": lines,
        "total_pieces": sum(int(line["required_qty"]) for line in lines),
        "wash_cents": sum(int(line["wash_cents"]) for line in lines),
        "replacement_cents": sum(int(line["replacement_total_cents"]) for line in lines),
    }
