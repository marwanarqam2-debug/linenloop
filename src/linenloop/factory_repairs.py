"""Repair-or-replace decisions for damaged garments.

The rule is stated, not improvised per garment: repair when the
repair cost is at or under a threshold share of replacement cost
(60% by default, in basis points), replace above it. The garment's
replacement cost and the threshold are snapshotted onto the
repair record, so the decision can be recomputed exactly after
prices move. Approval is second-person. Completing a repair
returns the garment to the laundry; completing a replacement
retires it, and the replacement garment enters stock as its own
record under the same programme. A garment with an open repair
cannot collect a second one.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.factory_common import (
    bps_share,
    require_bps,
    require_cents,
    require_second_person,
    stamp,
)
from linenloop.factory_garments import get_garment
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select

REPAIR_STATUSES = ("open", "approved", "completed", "rejected")
FAULT_KINDS = ("tear", "seam", "fastener", "contamination", "esd_damage", "wear")

_SELECT = (
    "SELECT x.*, g.code AS garment_code FROM factory_repairs x"
    " JOIN factory_garments g ON g.id = x.garment_id"
)


@mutation
def add_repair(
    db: Database,
    actor: str,
    code: str,
    garment_code: str,
    fault_kind: str,
    opened_on: str,
    repair_cents: int,
    threshold_bps: int = 6000,
) -> Row:
    code = v.require_code(code, "repair code")
    opened = v.parse_date(opened_on, "opened on")
    cost = require_cents(repair_cents, "repair cents")
    threshold = require_bps(threshold_bps, "threshold basis points")
    if threshold == 0:
        raise ValidationError("a repair threshold of zero would replace every garment")
    garment = get_garment(db, garment_code)
    if garment["status"] in ("retired", "lost", "issued"):
        raise StateError(f"garment {garment_code} is {garment['status']}; it cannot enter repair")
    open_repair = db.query_one(
        "SELECT code FROM factory_repairs WHERE garment_id = ? AND status IN ('open', 'approved')",
        (garment["id"],),
    )
    if open_repair is not None:
        raise ConflictError(f"garment {garment_code} already has open repair {open_repair['code']}")
    replacement = int(garment["replacement_cents"])
    decision = "repair" if cost <= bps_share(replacement, threshold) else "replace"
    create_coded(
        db,
        actor,
        "factory_repairs",
        "factory_repair",
        "repair",
        {
            "code": code,
            "garment_id": int(garment["id"]),
            "fault_kind": v.require_choice(fault_kind, FAULT_KINDS, "fault kind"),
            "opened_on": opened.isoformat(),
            "repair_cents": cost,
            "replacement_cents": replacement,
            "threshold_bps": threshold,
            "decision": decision,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    if garment["status"] != "repair":
        db.execute("UPDATE factory_garments SET status = 'repair' WHERE id = ?", (garment["id"],))
    return get_repair(db, code)


def get_repair(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "repair")


def list_repairs(
    db: Database, garment_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, REPAIR_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.opened_on, x.code",
        limit,
        ("g.code", garment_code or None),
        ("x.status", cleaned),
    )


@mutation
def approve_repair(db: Database, actor: str, code: str, on: str, approve: bool = True) -> Row:
    """Second-person approval (or rejection) of the stated decision."""
    repair = get_repair(db, code)
    if repair["status"] != "open":
        raise StateError(f"repair {code} is {repair['status']}; it cannot be decided")
    require_second_person(actor, str(repair["created_by"]), f"repair {code} approval")
    day = v.parse_date(on, "decided on")
    if day < v.parse_date(str(repair["opened_on"]), "opened on"):
        raise ValidationError("a repair cannot be decided before it was opened")
    status = "approved" if approve else "rejected"
    db.execute(
        "UPDATE factory_repairs SET status = ?, approved_by = ?, approved_on = ? WHERE id = ?",
        (status, actor, day.isoformat(), repair["id"]),
    )
    if not approve:
        db.execute(
            "UPDATE factory_garments SET status = 'quarantined' WHERE id = ?",
            (repair["garment_id"],),
        )
    audit_row(
        db,
        actor,
        "factory_repair.decide",
        "factory_repair",
        int(repair["id"]),
        {"code": code, "decision": repair["decision"], "status": status},
    )
    return get_repair(db, code)


@mutation
def complete_repair(db: Database, actor: str, code: str, on: str) -> Row:
    repair = get_repair(db, code)
    if repair["status"] != "approved":
        raise StateError(f"repair {code} is {repair['status']}; only approved work completes")
    day = v.parse_date(on, "completed on")
    if day < v.parse_date(str(repair["approved_on"]), "approved on"):
        raise ValidationError("a repair cannot complete before it was approved")
    garment_status = "in_laundry" if repair["decision"] == "repair" else "retired"
    db.execute(
        "UPDATE factory_repairs SET status = 'completed', completed_on = ? WHERE id = ?",
        (day.isoformat(), repair["id"]),
    )
    db.execute(
        "UPDATE factory_garments SET status = ? WHERE id = ?",
        (garment_status, repair["garment_id"]),
    )
    audit_row(
        db,
        actor,
        "factory_repair.complete",
        "factory_repair",
        int(repair["id"]),
        {"code": code, "decision": repair["decision"], "garment_status": garment_status},
    )
    result = get_repair(db, code)
    result["garment_status"] = garment_status
    return result
