"""Vehicle service schedules and maintenance events.

A schedule is due by date or by odometer, whichever comes first,
because a van doing double shifts wears brakes by miles while a
parked van still ages tyres by calendar. Recording an event advances
the schedule it satisfies; an event with no schedule is still recorded
(unscheduled work is real work) and simply advances nothing. The
current odometer for due checks is the highest reading the system has
seen for the vehicle, from maintenance events or fuel purchases,
since no telematics feed writes one directly.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.vehicles import get_vehicle

SERVICE_KINDS = ("service", "inspection", "tyres", "brakes")


def known_odometer_km(db: Database, vehicle_id: int) -> int | None:
    """Highest odometer reading seen for a vehicle, or None."""
    row = db.query_one(
        "SELECT MAX(odometer_km) AS km FROM ("
        " SELECT odometer_km FROM vehicle_maintenance_events WHERE vehicle_id = ?"
        " UNION ALL SELECT odometer_km FROM fuel_purchases WHERE vehicle_id = ?)",
        (vehicle_id, vehicle_id),
    )
    return int(row["km"]) if row and row["km"] is not None else None


def _next_due(
    interval_days: int | None,
    interval_km: int | None,
    last_done_on: str | None,
    last_odometer_km: int | None,
) -> tuple[str | None, int | None]:
    next_on = None
    if interval_days is not None and last_done_on is not None:
        next_on = (v.parse_date(last_done_on) + timedelta(days=interval_days)).isoformat()
    next_km = None
    if interval_km is not None and last_odometer_km is not None:
        next_km = last_odometer_km + interval_km
    return next_on, next_km


@mutation
def set_schedule(
    db: Database,
    actor: str,
    vehicle_code: str,
    kind: str,
    interval_days: int | None = None,
    interval_km: int | None = None,
    last_done_on: str | None = None,
    last_odometer_km: int | None = None,
) -> Row:
    """Create or replace the schedule for one vehicle and kind."""
    kind = v.require_choice(kind, SERVICE_KINDS, "service kind")
    if interval_days is None and interval_km is None:
        raise ValidationError("a schedule needs an interval in days, kilometres, or both")
    if interval_days is not None:
        v.require_int(interval_days, "interval days", 1, 3650)
    if interval_km is not None:
        v.require_int(interval_km, "interval km", 1, 1_000_000)
    done_on = v.parse_date(last_done_on, "last done date").isoformat() if last_done_on else None
    if last_odometer_km is not None:
        v.require_int(last_odometer_km, "last odometer km", 0, 10_000_000)
    vehicle = get_vehicle(db, vehicle_code)
    if vehicle["status"] == "retired":
        raise StateError(f"vehicle {vehicle_code} is retired")
    next_on, next_km = _next_due(interval_days, interval_km, done_on, last_odometer_km)
    db.execute(
        "INSERT INTO vehicle_service_schedules (vehicle_id, kind, interval_days,"
        " interval_km, last_done_on, last_odometer_km, next_due_on, next_due_km,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(vehicle_id, kind) DO UPDATE SET"
        " interval_days = excluded.interval_days, interval_km = excluded.interval_km,"
        " last_done_on = excluded.last_done_on,"
        " last_odometer_km = excluded.last_odometer_km,"
        " next_due_on = excluded.next_due_on, next_due_km = excluded.next_due_km",
        (
            vehicle["id"],
            kind,
            interval_days,
            interval_km,
            done_on,
            last_odometer_km,
            next_on,
            next_km,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "vehicle_service.schedule",
        "vehicle",
        int(vehicle["id"]),
        {"vehicle": vehicle_code, "kind": kind},
    )
    return get_schedule(db, vehicle_code, kind)


def get_schedule(db: Database, vehicle_code: str, kind: str) -> Row:
    kind = v.require_choice(kind, SERVICE_KINDS, "service kind")
    vehicle = get_vehicle(db, vehicle_code)
    row = db.query_one(
        "SELECT s.*, v.code AS vehicle_code, v.status AS vehicle_status"
        " FROM vehicle_service_schedules s JOIN vehicles v ON v.id = s.vehicle_id"
        " WHERE s.vehicle_id = ? AND s.kind = ?",
        (vehicle["id"], kind),
    )
    if row is None:
        raise StateError(f"vehicle {vehicle_code} has no {kind} schedule")
    return row


def list_schedules(db: Database, vehicle_code: str | None = None) -> list[Row]:
    if vehicle_code is not None:
        get_vehicle(db, vehicle_code)
    return db.query(
        "SELECT s.*, v.code AS vehicle_code, v.status AS vehicle_status"
        " FROM vehicle_service_schedules s JOIN vehicles v ON v.id = s.vehicle_id"
        " WHERE (? IS NULL OR v.code = ?) ORDER BY v.code, s.kind",
        (vehicle_code, vehicle_code),
    )


@mutation
def record_event(
    db: Database,
    actor: str,
    code: str,
    vehicle_code: str,
    kind: str,
    performed_on: str,
    odometer_km: int,
    cost_cents: int = 0,
    downtime_hours: int = 0,
    provider: str = "",
    notes: str = "",
) -> Row:
    code = v.require_code(code, "maintenance event code")
    kind = v.require_choice(kind, SERVICE_KINDS, "service kind")
    performed = v.parse_date(performed_on, "performed date")
    v.require_int(odometer_km, "odometer km", 0, 10_000_000)
    v.require_int(cost_cents, "cost", 0, 100_000_000)
    v.require_int(downtime_hours, "downtime hours", 0, 24 * 366)
    ensure_new_code(db, "vehicle_maintenance_events", code, "maintenance event")
    vehicle = get_vehicle(db, vehicle_code)
    if vehicle["status"] == "retired":
        raise StateError(f"vehicle {vehicle_code} is retired")
    known = known_odometer_km(db, int(vehicle["id"]))
    if known is not None and odometer_km < known:
        # Odometers do not run backwards; a lower reading is a typo
        # that would corrupt every cost-per-km figure downstream.
        raise ValidationError(
            f"odometer {odometer_km} is below the last reading {known} for {vehicle_code}"
        )
    cursor = db.execute(
        "INSERT INTO vehicle_maintenance_events (code, vehicle_id, kind, performed_on,"
        " odometer_km, cost_cents, downtime_hours, provider, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            vehicle["id"],
            kind,
            performed.isoformat(),
            odometer_km,
            cost_cents,
            downtime_hours,
            v.optional_text(provider, "provider", 200),
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    event_id = int(cursor.lastrowid or 0)
    schedule = db.query_one(
        "SELECT * FROM vehicle_service_schedules WHERE vehicle_id = ? AND kind = ?",
        (vehicle["id"], kind),
    )
    if schedule is not None:
        next_on, next_km = _next_due(
            schedule["interval_days"], schedule["interval_km"], performed.isoformat(), odometer_km
        )
        db.execute(
            "UPDATE vehicle_service_schedules SET last_done_on = ?,"
            " last_odometer_km = ?, next_due_on = ?, next_due_km = ? WHERE id = ?",
            (performed.isoformat(), odometer_km, next_on, next_km, schedule["id"]),
        )
    db.audit(
        actor,
        "vehicle_service.event",
        "vehicle_maintenance_event",
        event_id,
        {"code": code, "vehicle": vehicle_code, "kind": kind},
    )
    return get_event(db, code)


def get_event(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT e.*, v.code AS vehicle_code FROM vehicle_maintenance_events e"
        " JOIN vehicles v ON v.id = e.vehicle_id WHERE e.code = ?",
        code,
        "maintenance event",
        "maintenance event code",
    )


def list_events(
    db: Database, vehicle_code: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if kind is not None:
        kind = v.require_choice(kind, SERVICE_KINDS, "service kind")
    rows = list_coded(db, "vehicle_maintenance_events", limit, ("kind", kind))
    result = [get_event(db, str(row["code"])) for row in rows]
    if vehicle_code is not None:
        get_vehicle(db, vehicle_code)
        result = [row for row in result if row["vehicle_code"] == vehicle_code]
    result.sort(key=lambda row: (str(row["performed_on"]), str(row["code"])))
    return result


def due_report(
    db: Database, as_of: str, within_days: int = 30, within_km: int = 1000
) -> list[dict[str, Any]]:
    """Schedules overdue, due soon, or missing a baseline.

    A schedule with an interval but no last-done baseline cannot be
    judged; it is reported as ``no_baseline`` rather than silently
    treated as fine, because that is exactly how inspections lapse.
    ``active_overdue`` flags the dangerous combination: a vehicle
    still in service past its due point.
    """
    day = v.parse_date(as_of, "as-of date")
    v.require_int(within_days, "within days", 0, 3650)
    v.require_int(within_km, "within km", 0, 1_000_000)
    rows: list[dict[str, Any]] = []
    for schedule in list_schedules(db):
        if schedule["vehicle_status"] == "retired":
            continue
        known = known_odometer_km(db, int(schedule["vehicle_id"]))
        days_left = None
        if schedule["next_due_on"] is not None:
            days_left = (v.parse_date(str(schedule["next_due_on"])) - day).days
        km_left = None
        if schedule["next_due_km"] is not None and known is not None:
            km_left = int(schedule["next_due_km"]) - known
        no_baseline = schedule["next_due_on"] is None and schedule["next_due_km"] is None
        overdue = (days_left is not None and days_left < 0) or (km_left is not None and km_left < 0)
        due = (days_left is not None and days_left <= within_days) or (
            km_left is not None and km_left <= within_km
        )
        if not (no_baseline or due):
            continue
        status = "no_baseline" if no_baseline else "overdue" if overdue else "due"
        rows.append(
            {
                "vehicle_code": schedule["vehicle_code"],
                "vehicle_status": schedule["vehicle_status"],
                "kind": schedule["kind"],
                "last_done_on": schedule["last_done_on"],
                "next_due_on": schedule["next_due_on"],
                "days_left": days_left,
                "next_due_km": schedule["next_due_km"],
                "known_odometer_km": known,
                "km_left": km_left,
                "status": status,
                "active_overdue": status == "overdue" and schedule["vehicle_status"] == "active",
            }
        )
    rows.sort(
        key=lambda row: (
            0 if row["status"] == "overdue" else 1 if row["status"] == "due" else 2,
            str(row["vehicle_code"]),
            str(row["kind"]),
        )
    )
    return rows


def downtime_report(db: Database, period_start: str, period_end: str) -> list[dict[str, Any]]:
    """Maintenance downtime and spend per vehicle in a period."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT v.code AS vehicle_code, v.status AS vehicle_status,"
        " COUNT(e.id) AS events, COALESCE(SUM(e.downtime_hours), 0) AS downtime_hours,"
        " COALESCE(SUM(e.cost_cents), 0) AS cost_cents"
        " FROM vehicles v LEFT JOIN vehicle_maintenance_events e"
        "   ON e.vehicle_id = v.id AND e.performed_on BETWEEN ? AND ?"
        " GROUP BY v.id HAVING events > 0 ORDER BY downtime_hours DESC, v.code",
        (start.isoformat(), end.isoformat()),
    )


def cost_per_km_report(db: Database, period_start: str, period_end: str) -> list[dict[str, Any]]:
    """Maintenance cost per kilometre driven, per vehicle.

    Kilometres are the odometer span between the first and last event
    in the period; a vehicle with one event has spend but no span, so
    its rate is ``None`` rather than a fabricated figure.
    """
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT v.code AS vehicle_code, COUNT(e.id) AS events,"
        " COALESCE(SUM(e.cost_cents), 0) AS cost_cents,"
        " MIN(e.odometer_km) AS first_odometer_km,"
        " MAX(e.odometer_km) AS last_odometer_km"
        " FROM vehicles v JOIN vehicle_maintenance_events e ON e.vehicle_id = v.id"
        " WHERE e.performed_on BETWEEN ? AND ? GROUP BY v.id ORDER BY v.code",
        (start.isoformat(), end.isoformat()),
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        span = int(row["last_odometer_km"]) - int(row["first_odometer_km"])
        result.append(
            {
                **row,
                "distance_km": span,
                "cost_milli_cents_per_km": (
                    int(row["cost_cents"]) * 1000 // span if span > 0 else None
                ),
            }
        )
    return result
