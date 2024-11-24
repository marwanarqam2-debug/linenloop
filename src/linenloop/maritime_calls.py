"""Port calls: where a vessel is, and when.

A port call binds a vessel to a port for an explicit
arrival/departure window with the passengers disembarking and
embarking. The conflict rules are physical: one vessel cannot be
in two ports at once, and a port cannot berth more live calls than
it has berths. Passenger counts are bounded by the vessel's
berths, because a turnaround planned for more people than the ship
carries is a planning error that would otherwise surface as a
linen shortfall on the day.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_common import (
    CALL_PURPOSES,
    change_status,
    create_row,
    get_row,
    list_rows,
    moment_text,
    parse_window,
    require_count,
    stamp,
)
from linenloop.maritime_ports import get_port, require_active_port
from linenloop.maritime_routes import get_route, require_active_route
from linenloop.maritime_vessels import get_vessel, require_sailable_vessel
from linenloop.maritime_voyages import get_voyage

_CALL_SELECT = (
    "SELECT x.*, ve.code AS vessel_code, p.code AS port_code,"
    " vo.code AS voyage_code, r.code AS route_code"
    " FROM maritime_port_calls x"
    " JOIN maritime_vessels ve ON ve.id = x.vessel_id"
    " JOIN maritime_ports p ON p.id = x.port_id"
    " LEFT JOIN maritime_voyages vo ON vo.id = x.voyage_id"
    " LEFT JOIN maritime_routes r ON r.id = x.route_id"
)
CALL_STATUSES = ("planned", "confirmed", "in_port", "departed", "cancelled")
_CALL_TRANSITIONS = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("in_port", "cancelled"),
    "in_port": ("departed",),
    "departed": (),
    "cancelled": (),
}
_LIVE_CALLS = "('planned', 'confirmed', 'in_port')"


@mutation
def add_port_call(
    db: Database,
    actor: str,
    code: str,
    vessel_code: str,
    port_code: str,
    purpose: str,
    arrives_at: str,
    departs_at: str,
    passengers_disembark: int = 0,
    passengers_embark: int = 0,
    voyage_code: str | None = None,
    route_code: str | None = None,
) -> Row:
    """Book a port call, refusing vessel and berth conflicts.

    Overlap is half-open: a vessel departing at 10:00 may arrive
    elsewhere at 10:00. Berth capacity counts live calls overlapping
    the window at the same port; the call that would exceed the
    port's berths is refused, naming the port and its berth count.
    """
    code = v.require_code(code, "port call code")
    vessel = require_sailable_vessel(db, vessel_code)
    port = require_active_port(db, port_code)
    purpose = v.require_choice(purpose, CALL_PURPOSES, "purpose")
    arrives, departs, _minutes = parse_window(
        arrives_at, departs_at, "arrives at", "departs at", 1440 * 30
    )
    disembark = require_count(passengers_disembark, "passengers disembark")
    embark = require_count(passengers_embark, "passengers embark")
    berths = int(vessel["berths"])
    if disembark > berths or embark > berths:
        raise ValidationError(f"passenger counts exceed vessel {vessel_code} berths ({berths})")
    if purpose == "turnaround" and disembark + embark == 0:
        raise ValidationError("a turnaround call must disembark or embark passengers")
    voyage = get_voyage(db, voyage_code) if voyage_code else None
    if voyage is not None:
        if int(voyage["vessel_id"]) != int(vessel["id"]):
            raise ValidationError(
                f"voyage {voyage_code} belongs to vessel {voyage['vessel_code']}, not {vessel_code}"
            )
        if voyage["status"] in ("completed", "cancelled"):
            raise StateError(f"voyage {voyage_code} is {voyage['status']}")
        if not (
            str(voyage["starts_on"]) <= arrives.date().isoformat()
            and departs.date().isoformat() <= str(voyage["ends_on"])
        ):
            raise ValidationError(
                f"port call window falls outside voyage {voyage_code} "
                f"({voyage['starts_on']}..{voyage['ends_on']})"
            )
    route = None
    if route_code:
        route = require_active_route(db, route_code)
    elif voyage is not None and voyage["route_id"] is not None:
        route = get_route(db, str(voyage["route_code"]))
    if (
        voyage is not None
        and route is not None
        and voyage["route_id"] is not None
        and int(route["id"]) != int(voyage["route_id"])
    ):
        raise ValidationError(
            f"route {route_code} is not voyage {voyage_code}'s route {voyage['route_code']}"
        )
    arrives_text, departs_text = moment_text(arrives), moment_text(departs)
    vessel_clash = db.query_one(
        f"SELECT code FROM maritime_port_calls WHERE vessel_id = ?"  # noqa: S608
        f" AND status IN {_LIVE_CALLS}"
        " AND arrives_at < ? AND ? < departs_at ORDER BY arrives_at LIMIT 1",
        (vessel["id"], departs_text, arrives_text),
    )
    if vessel_clash:
        raise ConflictError(
            f"vessel {vessel_code} already holds port call {vessel_clash['code']} "
            "overlapping this window"
        )
    berthed = db.query_one(
        f"SELECT COUNT(*) AS n FROM maritime_port_calls WHERE port_id = ?"  # noqa: S608
        f" AND status IN {_LIVE_CALLS}"
        " AND arrives_at < ? AND ? < departs_at",
        (port["id"], departs_text, arrives_text),
    )
    if berthed and int(berthed["n"]) >= int(port["berths"]):
        raise ConflictError(
            f"port {port_code} has {port['berths']} berth(s), all taken over this window"
        )
    create_row(
        db,
        actor,
        "maritime_port_calls",
        "maritime_port_call",
        "port call",
        {
            "code": code,
            "voyage_id": voyage["id"] if voyage else None,
            "vessel_id": vessel["id"],
            "route_id": route["id"] if route else None,
            "port_id": port["id"],
            "purpose": purpose,
            "arrives_at": arrives_text,
            "departs_at": departs_text,
            "passengers_disembark": disembark,
            "passengers_embark": embark,
            "status": "planned",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "vessel": vessel_code, "port": port_code, "purpose": purpose},
    )
    return get_port_call(db, code)


def get_port_call(db: Database, code: str) -> Row:
    return get_row(db, _CALL_SELECT, code, "port call")


def list_port_calls(
    db: Database,
    code: str | None = None,
    vessel: str | None = None,
    port: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    if code:
        return get_port_call(db, code)
    cleaned = v.check_listing(limit, status, CALL_STATUSES)
    vessel_id = get_vessel(db, vessel)["id"] if vessel else None
    port_id = get_port(db, port)["id"] if port else None
    return list_rows(
        db,
        _CALL_SELECT,
        "x.arrives_at, x.code",
        limit,
        ("x.status", cleaned),
        ("x.vessel_id", vessel_id),
        ("x.port_id", port_id),
    )


@mutation
def set_port_call_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Confirm, berth, depart or cancel a port call.

    Cancelling a call with a live turnaround refuses: the linen plan
    must be cancelled first, so capacity is released explicitly
    rather than by deleting the reason it was held.
    """
    call = get_port_call(db, code)
    target = v.require_choice(status, CALL_STATUSES, "status")
    if target == "cancelled":
        turnaround = db.query_one(
            "SELECT code, status FROM maritime_turnarounds WHERE port_call_id = ?",
            (call["id"],),
        )
        if turnaround and turnaround["status"] in ("planned", "ready", "in_progress"):
            raise ConflictError(
                f"port call {code} holds live turnaround {turnaround['code']}; cancel it first"
            )
    change_status(
        db,
        actor,
        "maritime_port_calls",
        "maritime_port_call",
        "port call",
        call,
        code,
        target,
        _CALL_TRANSITIONS,
    )
    return get_port_call(db, code)


__all__ = [
    "CALL_STATUSES",
    "add_port_call",
    "get_port_call",
    "list_port_calls",
    "set_port_call_status",
]
