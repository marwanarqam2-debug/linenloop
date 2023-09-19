"""Dynamic rerouting when a running route meets reality.

Exceptions (breakdown, closed site, road closure, sick driver, late
running) are recorded against the route, a plan re-sequences the
remaining pending stops by nearest neighbour from where the van
actually is, and applying the plan rewrites only the pending stops'
sequence slots -- completed stops keep their history exactly where it
happened. ``routes.reorder_stops`` cannot do this: it requires a
planned route and the full stop list, which is right for planning and
wrong mid-route, so the pending-slot rewrite lives here. Moving a
stop to another route checks the receiving vehicle's capacity with
the same peak-load simulation dispatch uses.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.routes import get_route

EXCEPTION_KINDS = (
    "vehicle_breakdown",
    "site_closed",
    "road_closure",
    "driver_sick",
    "late_running",
)
EXCEPTION_STATUSES = ("open", "resolved")


@mutation
def report_exception(
    db: Database,
    actor: str,
    code: str,
    route_code: str,
    kind: str,
    reported_at: str,
    detail: str = "",
) -> Row:
    code = v.require_code(code, "route exception code")
    kind = v.require_choice(kind, EXCEPTION_KINDS, "exception kind")
    reported = v.parse_moment(reported_at, "reported at")
    if reported.tzinfo is not None:
        raise ValidationError("reported at must be a local time without an offset")
    ensure_new_code(db, "route_exceptions", code, "route exception")
    route = get_route(db, route_code)
    if route["status"] in ("completed", "cancelled"):
        raise StateError(f"route {route_code} is {route['status']}; it cannot raise exceptions")
    cursor = db.execute(
        "INSERT INTO route_exceptions (code, route_id, kind, reported_at, detail,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            route["id"],
            kind,
            reported.isoformat(timespec="minutes"),
            v.optional_text(detail, "detail"),
            actor,
            utc_now(),
        ),
    )
    exception_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "reroute.exception",
        "route_exception",
        exception_id,
        {"code": code, "route": route_code, "kind": kind},
    )
    return get_exception(db, code)


def get_exception(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT e.*, r.code AS route_code FROM route_exceptions e"
        " JOIN routes r ON r.id = e.route_id WHERE e.code = ?",
        code,
        "route exception",
        "route exception code",
    )


def list_exceptions(
    db: Database, route_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, EXCEPTION_STATUSES, "status")
    rows = list_coded(db, "route_exceptions", limit, ("status", status))
    result = [get_exception(db, str(row["code"])) for row in rows]
    if route_code is not None:
        get_route(db, route_code)
        result = [row for row in result if row["route_code"] == route_code]
    result.sort(key=lambda row: (str(row["reported_at"]), str(row["code"])))
    return result[:limit]


@mutation
def resolve_exception(
    db: Database, actor: str, code: str, resolution: str = "", resolved_at: str | None = None
) -> Row:
    exception = get_exception(db, code)
    if exception["status"] != "open":
        raise StateError(f"exception {code} is already {exception['status']}")
    resolved = (
        v.parse_moment(resolved_at, "resolved at").isoformat(timespec="minutes")
        if resolved_at
        else utc_now()[:16]
    )
    if resolved < str(exception["reported_at"]):
        raise ValidationError("resolved at must not be before reported at")
    db.execute(
        "UPDATE route_exceptions SET status = 'resolved', resolution = ?,"
        " resolved_at = ? WHERE id = ?",
        (v.optional_text(resolution, "resolution"), resolved, exception["id"]),
    )
    db.audit(actor, "reroute.resolve", "route_exception", int(exception["id"]), {"code": code})
    return get_exception(db, code)
