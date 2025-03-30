"""Disaster-relief operations and their linen demands.

An operation is declared, mobilises, runs, demobilises and closes;
demands state pieces needed per item and track allocated (promised
by an allocation run) separately from delivered (physically
dispatched), because in a shortage the gap between the two is
exactly what a coordinator must see. Priority 1..5 is the weight
allocation runs use when a stockpile cannot cover every operation:
a priority-5 operation's outstanding piece counts five times a
priority-1 piece in the split, and that rule is stated here rather
than buried in the allocator.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    RELIEF_KINDS,
    audit,
    create_row,
    date_text,
    fetch_coded,
    insert_child_row,
    item_row,
    parse_day,
    ratio_bps,
    refuse_duplicate_line,
    require_pieces,
    stamp,
)
from linenloop.errors import StateError
from linenloop.records import check_transition, record_status_change

_SELECT = "SELECT x.* FROM defence_relief_ops x"
RELIEF_STATUSES = ("declared", "mobilising", "active", "demobilising", "closed", "cancelled")
_TRANSITIONS = {
    "declared": ("mobilising", "cancelled"),
    "mobilising": ("active", "cancelled"),
    "active": ("demobilising",),
    "demobilising": ("closed",),
    "closed": (),
    "cancelled": (),
}
# Operations in these states may receive allocations.
ALLOCATABLE_STATUSES = ("mobilising", "active")


@mutation
def add_relief_op(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    location: str,
    starts_on: str,
    beneficiaries: int = 0,
    priority: int = 3,
) -> Row:
    """Declare a relief operation; demands and mobilisation follow."""
    code = v.require_code(code, "relief operation code")
    create_row(
        db,
        actor,
        "defence_relief_ops",
        "defence_relief_op",
        "relief operation",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "kind": v.require_choice(kind, RELIEF_KINDS, "relief kind"),
            "location": v.require_text(location, "location"),
            "beneficiaries": require_pieces(beneficiaries, "beneficiaries"),
            "priority": v.require_strict_int(priority, "priority", 1, 5),
            "starts_on": date_text(parse_day(starts_on, "starts on")),
            "status": "declared",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": kind.strip().lower()},
    )
    return get_relief_op(db, code)


def fetch_relief_op(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "relief operation")


def get_relief_op(db: Database, code: str) -> Row:
    op = fetch_relief_op(db, code)
    demands = db.query(
        "SELECT d.*, i.code AS item_code FROM defence_relief_demands d"
        " JOIN items i ON i.id = d.item_id WHERE d.op_id = ? ORDER BY i.code",
        (op["id"],),
    )
    for demand in demands:
        demand["outstanding"] = int(demand["needed"]) - int(demand["allocated"])
        demand["undelivered"] = int(demand["allocated"]) - int(demand["delivered"])
        demand["fill_bps"] = ratio_bps(int(demand["delivered"]), int(demand["needed"]))
    op["demands"] = demands
    op["needed_pieces"] = sum(int(d["needed"]) for d in demands)
    op["allocated_pieces"] = sum(int(d["allocated"]) for d in demands)
    op["delivered_pieces"] = sum(int(d["delivered"]) for d in demands)
    op["shortfall_pieces"] = op["needed_pieces"] - op["allocated_pieces"]
    op["fill_bps"] = ratio_bps(op["delivered_pieces"], op["needed_pieces"])
    return op


@mutation
def add_relief_demand(db: Database, actor: str, op_code: str, item_code: str, needed: int) -> Row:
    """State one item demand; closed operations take no new demands."""
    op = fetch_relief_op(db, op_code)
    if op["status"] in ("closed", "cancelled", "demobilising"):
        raise StateError(f"relief operation {op_code} is {op['status']}; demands are frozen")
    item = item_row(db, item_code)
    refuse_duplicate_line(db, "defence_relief_demands", "op_id", int(op["id"]), int(item["id"]))
    insert_child_row(
        db,
        "defence_relief_demands",
        {
            "op_id": op["id"],
            "item_id": item["id"],
            "needed": require_pieces(needed, "needed pieces", 1),
        },
    )
    audit(
        db,
        actor,
        "defence_relief_op.demand_add",
        "defence_relief_op",
        int(op["id"]),
        {"code": op_code, "item": item_code, "needed": needed},
    )
    return get_relief_op(db, op_code)


@mutation
def set_relief_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Move an operation through mobilisation to closure.

    Closing with pieces allocated but never dispatched would strand
    a stockpile reservation forever, so demobilisation must resolve
    every promise -- dispatch it or cancel the allocation -- first.
    """
    status = v.require_choice(status, RELIEF_STATUSES, "status")
    op = get_relief_op(db, code)
    check_transition(str(op["status"]), status, _TRANSITIONS, "relief operation", code)
    if status == "closed":
        undelivered = int(op["allocated_pieces"]) - int(op["delivered_pieces"])
        if undelivered:
            raise StateError(
                f"relief operation {code} has {undelivered} allocated piece(s)"
                " never dispatched; dispatch or cancel the allocation first"
            )
    record_status_change(db, actor, "defence_relief_ops", "defence_relief_op", code, op, status)
    return get_relief_op(db, code)
