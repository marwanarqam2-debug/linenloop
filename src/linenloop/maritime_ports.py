"""Ports: berths, stated laundry capacity, turnaround crews.

A port is where ship linen work physically happens, so it carries
the two capacities every later feasibility answer rests on: how
many vessels it can berth at once, and how many pieces its laundry
can finish in a day. Both are stated by the operator and never
defaulted -- a turnaround judged feasible against an invented
capacity would strand a ship at embarkation. Closing a port refuses
while live port calls still point at it; reopening is explicit.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.maritime_common import (
    change_status,
    create_row,
    get_row,
    list_rows,
    require_count,
    stamp,
)

_SELECT = "SELECT x.* FROM maritime_ports x"
STATUSES = ("active", "closed")
_TRANSITIONS = {"active": ("closed",), "closed": ("active",)}


@mutation
def add_port(
    db: Database,
    actor: str,
    code: str,
    name: str,
    country: str,
    berths: int,
    laundry_capacity_pieces_per_day: int,
    turnaround_crews: int,
) -> Row:
    """Create a port with its berth and laundry capacities stated."""
    code = v.require_code(code, "port code")
    create_row(
        db,
        actor,
        "maritime_ports",
        "maritime_port",
        "port",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "country": v.require_text(country, "country", 100),
            "berths": require_count(berths, "berths", 1, 500),
            "laundry_capacity_pieces_per_day": require_count(
                laundry_capacity_pieces_per_day, "laundry capacity pieces per day", 1
            ),
            "turnaround_crews": require_count(turnaround_crews, "turnaround crews", 0, 1000),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "berths": berths},
    )
    return get_port(db, code)


def get_port(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "port")


def list_ports(
    db: Database, code: str | None = None, status: str | None = None, limit: int = 500
) -> Row | list[Row]:
    """One port by code, or the port list filtered by status."""
    if code:
        return port_detail(db, code)
    cleaned = v.check_listing(limit, status, STATUSES)
    return list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))


def port_detail(db: Database, code: str) -> Row:
    """A port with its live commitments counted in one query."""
    port = get_port(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM maritime_vessels WHERE home_port_id = ?) AS home_vessels,"
        " (SELECT COUNT(*) FROM maritime_port_calls WHERE port_id = ?"
        "   AND status IN ('planned', 'confirmed', 'in_port')) AS live_calls,"
        " (SELECT COUNT(*) FROM maritime_turnarounds t"
        "   JOIN maritime_port_calls c ON c.id = t.port_call_id"
        "   WHERE c.port_id = ? AND t.status IN ('planned', 'ready', 'in_progress'))"
        "   AS open_turnarounds,"
        " (SELECT COALESCE(SUM(t.required_pieces), 0) FROM maritime_turnarounds t"
        "   JOIN maritime_port_calls c ON c.id = t.port_call_id"
        "   WHERE c.port_id = ? AND t.status IN ('planned', 'ready', 'in_progress'))"
        "   AS committed_pieces",
        (port["id"], port["id"], port["id"], port["id"]),
    )
    if counts:
        port.update(counts)
    return port


@mutation
def set_port_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Close or reopen a port; closing refuses over live port calls."""
    port = get_port(db, code)
    target = v.require_choice(status, STATUSES, "status")
    if target == "closed":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM maritime_port_calls WHERE port_id = ?"
            " AND status IN ('planned', 'confirmed', 'in_port')",
            (port["id"],),
        )
        if live and int(live["n"]) > 0:
            raise ConflictError(
                f"port {code} still holds {live['n']} live port call(s); "
                "depart or cancel them before closing"
            )
    change_status(
        db, actor, "maritime_ports", "maritime_port", "port", port, code, target, _TRANSITIONS
    )
    return get_port(db, code)


def require_active_port(db: Database, code: str) -> Row:
    port = get_port(db, code)
    if port["status"] != "active":
        raise StateError(f"port {code} is closed; new maritime work needs an active port")
    return port


def port_capacity_on(db: Database, code: str, on: str) -> dict[str, object]:
    """Committed turnaround pieces at a port on one day vs its capacity.

    Commitment is the required pieces of live turnarounds whose swap
    window starts that day; the comparison is against the full daily
    laundry capacity, so a day can read within capacity here while a
    single short window inside it is still infeasible -- the
    turnaround plan itself carries that window-level answer.
    """
    port = get_port(db, code)
    day = v.parse_date(on, "capacity date").isoformat()
    row = db.query_one(
        "SELECT COUNT(*) AS turnarounds,"
        " COALESCE(SUM(t.required_pieces), 0) AS committed_pieces,"
        " COALESCE(SUM(t.shortfall_pieces), 0) AS shortfall_pieces"
        " FROM maritime_turnarounds t"
        " JOIN maritime_port_calls c ON c.id = t.port_call_id"
        " WHERE c.port_id = ? AND substr(t.window_start, 1, 10) = ?"
        " AND t.status IN ('planned', 'ready', 'in_progress')",
        (port["id"], day),
    )
    capacity = int(port["laundry_capacity_pieces_per_day"])
    committed = int(row["committed_pieces"]) if row else 0
    return {
        "port_code": code,
        "on": day,
        "capacity_pieces_per_day": capacity,
        "committed_pieces": committed,
        "headroom_pieces": capacity - committed,
        "turnarounds": int(row["turnarounds"]) if row else 0,
        "shortfall_pieces": int(row["shortfall_pieces"]) if row else 0,
        "over_capacity": committed > capacity,
    }


__all__ = [
    "STATUSES",
    "add_port",
    "get_port",
    "list_ports",
    "port_capacity_on",
    "port_detail",
    "require_active_port",
    "set_port_status",
]
