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

from datetime import datetime, timedelta
from typing import Any

from linenloop import geo
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.routes import get_route, list_stops

EXCEPTION_KINDS = (
    "vehicle_breakdown",
    "site_closed",
    "road_closure",
    "driver_sick",
    "late_running",
)
EXCEPTION_STATUSES = ("open", "resolved")
DEFAULT_SPEED_KMH_MILLI = 30_000
DEFAULT_SERVICE_MINUTES = 10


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


def _start_position(
    db: Database, route: Row, stops: list[Row], latitude: float | None, longitude: float | None
) -> tuple[geo.Point, str]:
    if (latitude is None) != (longitude is None):
        raise ValidationError("current position needs both latitude and longitude")
    if latitude is not None and longitude is not None:
        return geo.require_point(latitude, longitude, "current position"), "given"
    done = [stop for stop in stops if stop["status"] != "pending"]
    for stop in reversed(done):
        if stop["latitude"] is not None and stop["longitude"] is not None:
            return (float(stop["latitude"]), float(stop["longitude"])), "last_stop"
    if route["depot_latitude"] is not None and route["depot_longitude"] is not None:
        return (float(route["depot_latitude"]), float(route["depot_longitude"])), "depot"
    raise ValidationError(
        f"route {route['code']} has no depot coordinates and no completed stop"
        " to reroute from; give the current position"
    )


def _travel_minutes(km_milli: int, speed_kmh_milli: int) -> int:
    # milli-km at milli-km/h: minutes = km_milli * 60 / speed_milli,
    # rounded up so an ETA never promises earlier than the arithmetic.
    return -(-km_milli * 60 // speed_kmh_milli)


def plan_reroute(
    db: Database,
    route_code: str,
    exception_code: str | None = None,
    current_latitude: float | None = None,
    current_longitude: float | None = None,
    depart_at: str | None = None,
    speed_kmh_milli: int = DEFAULT_SPEED_KMH_MILLI,
    service_minutes: int = DEFAULT_SERVICE_MINUTES,
) -> dict[str, Any]:
    """Re-sequence pending stops by nearest neighbour; writes nothing.

    Stops without site coordinates cannot be ordered by distance;
    they are appended in their current order and named in
    ``unplaced`` rather than dropped from the plan. ETAs use a stated
    average speed plus per-stop service time, and a stop whose ETA
    passes its site window end is flagged, not hidden.
    """
    v.require_int(speed_kmh_milli, "speed km/h milli", 1000, 200_000)
    v.require_int(service_minutes, "service minutes", 0, 240)
    route = get_route(db, route_code)
    if route["status"] in ("completed", "cancelled"):
        raise StateError(f"route {route_code} is {route['status']}; nothing to reroute")
    exception = None
    if exception_code is not None:
        exception = get_exception(db, exception_code)
        if exception["route_code"] != route_code:
            raise ValidationError(
                f"exception {exception_code} belongs to route {exception['route_code']}"
            )
    stops = list_stops(db, route_code)
    pending = [stop for stop in stops if stop["status"] == "pending"]
    start, start_source = _start_position(db, route, stops, current_latitude, current_longitude)
    if depart_at is not None:
        depart = v.parse_moment(depart_at, "depart at")
    elif exception is not None:
        depart = v.parse_moment(str(exception["reported_at"]), "reported at")
    else:
        depart = datetime.fromisoformat(f"{route['scheduled_on']}T08:00")
    placed = [stop for stop in pending if stop["latitude"] is not None]
    unplaced = [stop for stop in pending if stop["latitude"] is None]
    by_code = {str(stop["delivery_code"]): stop for stop in pending}
    ordered = geo.nearest_neighbour_order(
        start,
        [
            (str(stop["delivery_code"]), float(stop["latitude"]), float(stop["longitude"]))
            for stop in placed
        ],
    )
    planned: list[dict[str, Any]] = []
    moment = depart
    for entry in ordered:
        stop = by_code[str(entry["code"])]
        moment += timedelta(minutes=_travel_minutes(int(entry["leg_km_milli"]), speed_kmh_milli))
        eta = moment
        window_end = str(stop["window_end"] or "")
        planned.append(
            {
                "delivery_code": entry["code"],
                "customer_code": stop["customer_code"],
                "site_code": stop["site_code"],
                "leg_km_milli": entry["leg_km_milli"],
                "cumulative_km_milli": entry["cumulative_km_milli"],
                "eta": eta.isoformat(timespec="minutes"),
                "window_start": stop["window_start"],
                "window_end": stop["window_end"],
                "misses_window": bool(window_end) and eta.strftime("%H:%M") > window_end,
                "placed": True,
            }
        )
        moment += timedelta(minutes=service_minutes)
    for stop in unplaced:
        planned.append(
            {
                "delivery_code": stop["delivery_code"],
                "customer_code": stop["customer_code"],
                "site_code": stop["site_code"],
                "leg_km_milli": None,
                "cumulative_km_milli": None,
                "eta": None,
                "window_start": stop["window_start"],
                "window_end": stop["window_end"],
                "misses_window": False,
                "placed": False,
            }
        )
    original_points = [(float(stop["latitude"]), float(stop["longitude"])) for stop in placed]
    original_km = geo.route_distance_km_milli([start, *original_points])
    planned_km = int(ordered[-1]["cumulative_km_milli"]) if ordered else 0
    return {
        "route_code": route_code,
        "exception_code": exception_code,
        "exception_kind": exception["kind"] if exception else None,
        "start_source": start_source,
        "start_latitude": start[0],
        "start_longitude": start[1],
        "depart_at": depart.isoformat(timespec="minutes"),
        "speed_kmh_milli": speed_kmh_milli,
        "service_minutes": service_minutes,
        "stops": planned,
        "ordered_delivery_codes": [str(stop["delivery_code"]) for stop in planned],
        "unplaced": [str(stop["delivery_code"]) for stop in unplaced],
        "window_misses": [str(stop["delivery_code"]) for stop in planned if stop["misses_window"]],
        "original_km_milli": original_km,
        "planned_km_milli": planned_km,
        "added_km_milli": planned_km - original_km,
        "added_minutes": _travel_minutes(planned_km - original_km, speed_kmh_milli)
        if planned_km >= original_km
        else -_travel_minutes(original_km - planned_km, speed_kmh_milli),
    }


@mutation
def apply_reroute(
    db: Database, actor: str, route_code: str, ordered_delivery_codes: list[str], reason: str
) -> Row:
    """Apply a pending-stop order, keeping completed stops in place.

    The pending stops take the sequence slots pending stops already
    hold, in the new order, so history (sequences of completed and
    skipped stops) is never rewritten by a mid-route change.
    """
    reason = v.require_text(reason, "reason")
    if len(set(ordered_delivery_codes)) != len(ordered_delivery_codes):
        raise ValidationError("reroute order names a delivery twice")
    route = get_route(db, route_code)
    if route["status"] not in ("planned", "dispatched"):
        raise StateError(f"route {route_code} is {route['status']}; stops cannot move")
    stops = db.query(
        "SELECT rs.id, rs.sequence, rs.status, d.code AS delivery_code"
        " FROM route_stops rs JOIN deliveries d ON d.id = rs.delivery_id"
        " WHERE rs.route_id = ? ORDER BY rs.sequence",
        (route["id"],),
    )
    pending = [stop for stop in stops if stop["status"] == "pending"]
    if sorted(ordered_delivery_codes) != sorted(str(stop["delivery_code"]) for stop in pending):
        raise ValidationError("reroute order must name exactly the route's pending stops")
    slots = sorted(int(stop["sequence"]) for stop in pending)
    by_code = {str(stop["delivery_code"]): stop for stop in pending}
    # Two passes through negative sequences, as in routes._renumber,
    # so the unique (route_id, sequence) constraint never collides.
    for slot, code in zip(slots, ordered_delivery_codes, strict=True):
        db.execute("UPDATE route_stops SET sequence = ? WHERE id = ?", (-slot, by_code[code]["id"]))
    for slot, code in zip(slots, ordered_delivery_codes, strict=True):
        db.execute("UPDATE route_stops SET sequence = ? WHERE id = ?", (slot, by_code[code]["id"]))
    db.audit(
        actor,
        "reroute.apply",
        "route",
        int(route["id"]),
        {"route": route_code, "stops": ordered_delivery_codes, "reason": reason},
    )
    return get_route(db, route_code)


def _delivery_load(db: Database, delivery_id: int) -> tuple[int, int, int, int]:
    row = db.query_one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN dl.kind = 'deliver'"
        "   THEN dl.quantity_planned * i.weight_grams END), 0) AS deliver_grams,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'collect'"
        "   THEN dl.quantity_planned * i.weight_grams END), 0) AS collect_grams,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'deliver'"
        "   THEN dl.quantity_planned END), 0) AS deliver_pieces,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'collect'"
        "   THEN dl.quantity_planned END), 0) AS collect_pieces"
        " FROM delivery_lines dl JOIN items i ON i.id = dl.item_id"
        " WHERE dl.delivery_id = ?",
        (delivery_id,),
    )
    if row is None:  # pragma: no cover - aggregate always returns a row
        return 0, 0, 0, 0
    return (
        int(row["deliver_grams"]),
        int(row["collect_grams"]),
        int(row["deliver_pieces"]),
        int(row["collect_pieces"]),
    )


def _peak_load(loads: list[tuple[int, int, int, int]]) -> tuple[int, int]:
    grams = sum(load[0] for load in loads)
    pieces = sum(load[2] for load in loads)
    peak_grams, peak_pieces = grams, pieces
    for deliver_grams, collect_grams, deliver_pieces, collect_pieces in loads:
        grams += collect_grams - deliver_grams
        pieces += collect_pieces - deliver_pieces
        peak_grams = max(peak_grams, grams)
        peak_pieces = max(peak_pieces, pieces)
    return peak_grams, peak_pieces


@mutation
def move_stop(
    db: Database, actor: str, delivery_code: str, from_route_code: str, to_route_code: str
) -> Row:
    """Transfer one pending stop to another route, capacity-checked.

    The receiving route must still be planned (its van has not left),
    run the same day, and carry the stop within its vehicle's gram
    and piece capacities at the simulated peak, not just on paper.
    """
    if from_route_code == to_route_code:
        raise ValidationError("source and destination routes are the same")
    source = get_route(db, from_route_code)
    target = get_route(db, to_route_code)
    if source["status"] not in ("planned", "dispatched"):
        raise StateError(f"route {from_route_code} is {source['status']}")
    if target["status"] != "planned":
        raise StateError(f"route {to_route_code} is {target['status']}; stops join planned routes")
    if str(source["scheduled_on"]) != str(target["scheduled_on"]):
        raise ValidationError(
            f"routes run different days: {source['scheduled_on']} and {target['scheduled_on']}"
        )
    delivery = get_delivery(db, delivery_code)
    stop = db.query_one(
        "SELECT * FROM route_stops WHERE route_id = ? AND delivery_id = ?",
        (source["id"], delivery["id"]),
    )
    if stop is None:
        raise NotFoundError(f"delivery {delivery_code} is not a stop on {from_route_code}")
    if stop["status"] != "pending":
        raise StateError(f"stop {delivery_code} is already {stop['status']}")
    target_stops = list_stops(db, to_route_code)
    loads = [
        (
            int(entry["deliver_grams"]),
            int(entry["collect_grams"]),
            int(entry["deliver_pieces"]),
            int(entry["collect_pieces"]),
        )
        for entry in target_stops
    ]
    loads.append(_delivery_load(db, int(delivery["id"])))
    peak_grams, peak_pieces = _peak_load(loads)
    if peak_grams > int(target["capacity_grams"]) or peak_pieces > int(target["capacity_pieces"]):
        raise ConflictError(
            f"moving {delivery_code} overloads {to_route_code}: peak"
            f" {peak_grams}g/{peak_pieces} pieces over capacity"
            f" {target['capacity_grams']}g/{target['capacity_pieces']} pieces"
        )
    # Pending stops keep the pending slots (minus the moved stop's),
    # so completed stops keep their historical sequences, as in
    # apply_reroute; the vacated slot simply disappears.
    pending_slots = [
        int(entry["sequence"])
        for entry in db.query(
            "SELECT sequence FROM route_stops WHERE route_id = ? AND status = 'pending'"
            " AND id <> ? ORDER BY sequence",
            (source["id"], stop["id"]),
        )
    ]
    db.execute("DELETE FROM route_stops WHERE id = ?", (stop["id"],))
    remaining = db.query(
        "SELECT id FROM route_stops WHERE route_id = ? AND status = 'pending' ORDER BY sequence",
        (source["id"],),
    )
    for slot, entry in zip(pending_slots, remaining, strict=True):
        db.execute("UPDATE route_stops SET sequence = ? WHERE id = ?", (-slot, entry["id"]))
    for slot, entry in zip(pending_slots, remaining, strict=True):
        db.execute("UPDATE route_stops SET sequence = ? WHERE id = ?", (slot, entry["id"]))
    next_sequence = max((int(entry["sequence"]) for entry in target_stops), default=0) + 1
    db.execute(
        "INSERT INTO route_stops (route_id, delivery_id, sequence) VALUES (?, ?, ?)",
        (target["id"], delivery["id"], next_sequence),
    )
    db.audit(
        actor,
        "reroute.move_stop",
        "route",
        int(target["id"]),
        {"delivery": delivery_code, "from": from_route_code, "to": to_route_code},
    )
    return get_route(db, to_route_code)
