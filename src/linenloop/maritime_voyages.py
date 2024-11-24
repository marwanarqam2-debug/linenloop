"""Voyages: a vessel bound to a date span, optionally on a route.

A voyage binds a vessel (and optionally a route) to explicit start
and end dates; one vessel holds at most one live voyage over any
span. Cancelling a planned voyage cancels its planned/confirmed
port calls with it, each audited, so no orphan call survives to
claim a berth. Completing requires every call departed or
cancelled and at least one departure. Port calls themselves live
in :mod:`linenloop.maritime_calls`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.maritime_common import (
    audit,
    change_status,
    create_row,
    get_row,
    list_rows,
    stamp,
)
from linenloop.maritime_routes import require_active_route
from linenloop.maritime_vessels import get_vessel, require_sailable_vessel
from linenloop.records import check_transition

_VOYAGE_SELECT = (
    "SELECT x.*, ve.code AS vessel_code, r.code AS route_code"
    " FROM maritime_voyages x"
    " JOIN maritime_vessels ve ON ve.id = x.vessel_id"
    " LEFT JOIN maritime_routes r ON r.id = x.route_id"
)
VOYAGE_STATUSES = ("planned", "sailing", "completed", "cancelled")
_VOYAGE_TRANSITIONS = {
    "planned": ("sailing", "cancelled"),
    "sailing": ("completed",),
    "completed": (),
    "cancelled": (),
}


@mutation
def add_voyage(
    db: Database,
    actor: str,
    code: str,
    vessel_code: str,
    route_code: str | None,
    starts_on: str,
    ends_on: str,
) -> Row:
    """Plan a voyage for an active vessel over an explicit date span."""
    code = v.require_code(code, "voyage code")
    vessel = require_sailable_vessel(db, vessel_code)
    route = require_active_route(db, route_code) if route_code else None
    start, end = v.parse_period(starts_on, ends_on)
    if (end - start).days > 365:
        raise ValidationError("a voyage spans at most 366 days")
    overlap = db.query_one(
        "SELECT code FROM maritime_voyages WHERE vessel_id = ?"
        " AND status IN ('planned', 'sailing')"
        " AND starts_on <= ? AND ? <= ends_on ORDER BY starts_on LIMIT 1",
        (vessel["id"], end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"vessel {vessel_code} already holds voyage {overlap['code']} overlapping this span"
        )
    create_row(
        db,
        actor,
        "maritime_voyages",
        "maritime_voyage",
        "voyage",
        {
            "code": code,
            "vessel_id": vessel["id"],
            "route_id": route["id"] if route else None,
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "status": "planned",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "vessel": vessel_code, "route": route_code or ""},
    )
    return get_voyage(db, code)


def get_voyage(db: Database, code: str) -> Row:
    return get_row(db, _VOYAGE_SELECT, code, "voyage")


def list_voyages(
    db: Database,
    code: str | None = None,
    vessel: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    if code:
        return voyage_detail(db, code)
    cleaned = v.check_listing(limit, status, VOYAGE_STATUSES)
    vessel_id = get_vessel(db, vessel)["id"] if vessel else None
    return list_rows(
        db,
        _VOYAGE_SELECT,
        "x.starts_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.vessel_id", vessel_id),
    )


def voyage_detail(db: Database, code: str) -> Row:
    voyage = get_voyage(db, code)
    calls = db.query(
        "SELECT c.code, c.purpose, c.arrives_at, c.departs_at, c.status,"
        " c.passengers_disembark, c.passengers_embark,"
        " p.code AS port_code FROM maritime_port_calls c"
        " JOIN maritime_ports p ON p.id = c.port_id"
        " WHERE c.voyage_id = ? ORDER BY c.arrives_at, c.code",
        (voyage["id"],),
    )
    voyage["port_calls"] = calls
    voyage["port_call_count"] = len(calls)
    voyage["passengers_disembark"] = sum(int(call["passengers_disembark"]) for call in calls)
    voyage["passengers_embark"] = sum(int(call["passengers_embark"]) for call in calls)
    return voyage


@mutation
def set_voyage_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Sail, complete or cancel a voyage, guarding its port calls.

    Cancelling a planned voyage cancels its planned/confirmed calls
    with it, each audited, so no orphan call survives to claim a
    berth. Completing requires every call departed or cancelled and
    at least one departure: a voyage that never called anywhere did
    not sail.
    """
    voyage = get_voyage(db, code)
    target = v.require_choice(status, VOYAGE_STATUSES, "status")
    check_transition(str(voyage["status"]), target, _VOYAGE_TRANSITIONS, "voyage", code)
    calls = db.query(
        "SELECT id, code, status FROM maritime_port_calls WHERE voyage_id = ? ORDER BY arrives_at",
        (voyage["id"],),
    )
    if target == "sailing" and not calls:
        raise ConflictError(f"voyage {code} has no port calls; it cannot sail")
    if target == "completed":
        open_calls = [c for c in calls if c["status"] in ("planned", "confirmed", "in_port")]
        if open_calls:
            raise ConflictError(f"voyage {code} still holds {len(open_calls)} open port call(s)")
        if not any(c["status"] == "departed" for c in calls):
            raise ConflictError(f"voyage {code} never departed a port; it cannot complete")
    if target == "cancelled" and any(c["status"] in ("in_port", "departed") for c in calls):
        raise ConflictError(f"voyage {code} has calls in port or departed; it cannot cancel")
    change_status(
        db,
        actor,
        "maritime_voyages",
        "maritime_voyage",
        "voyage",
        voyage,
        code,
        target,
        _VOYAGE_TRANSITIONS,
    )
    if target == "cancelled":
        for call in calls:
            if call["status"] in ("planned", "confirmed"):
                db.execute(
                    "UPDATE maritime_port_calls SET status = 'cancelled' WHERE id = ?",
                    (call["id"],),
                )
                audit(
                    db,
                    actor,
                    "maritime_port_call.status",
                    "maritime_port_call",
                    int(call["id"]),
                    {
                        "code": call["code"],
                        "from": call["status"],
                        "to": "cancelled",
                        "voyage": code,
                    },
                )
    return get_voyage(db, code)


__all__ = [
    "VOYAGE_STATUSES",
    "add_voyage",
    "get_voyage",
    "list_voyages",
    "set_voyage_status",
    "voyage_detail",
]
