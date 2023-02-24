"""Fuel purchases and consumption between full tanks.

Consumption is only measurable full-tank to full-tank: the litres
bought between two brimmed tanks are the litres burned over that
distance, while partial fills in between are just timing. Purchases
are append-only and chronological per vehicle, with a monotonic
odometer, because one backdated or mistyped reading silently poisons
every segment that spans it. Anomalies compare each segment against
the rolling median of the segments before it, so a van is judged
against its own history, not the fleet's.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.vehicles import get_vehicle


@mutation
def record_purchase(
    db: Database,
    actor: str,
    code: str,
    vehicle_code: str,
    purchased_on: str,
    litres_milli: int,
    cost_cents: int,
    odometer_km: int,
    station: str = "",
    full_tank: bool = False,
) -> Row:
    code = v.require_code(code, "fuel purchase code")
    purchased = v.parse_date(purchased_on, "purchased date")
    v.require_int(litres_milli, "litres milli", 1, 10_000_000)
    v.require_int(cost_cents, "cost", 0, 100_000_000)
    v.require_int(odometer_km, "odometer km", 0, 10_000_000)
    ensure_new_code(db, "fuel_purchases", code, "fuel purchase")
    vehicle = get_vehicle(db, vehicle_code)
    if vehicle["status"] == "retired":
        raise StateError(f"vehicle {vehicle_code} is retired")
    latest = db.query_one(
        "SELECT purchased_on, odometer_km FROM fuel_purchases WHERE vehicle_id = ?"
        " ORDER BY purchased_on DESC, odometer_km DESC, id DESC LIMIT 1",
        (vehicle["id"],),
    )
    if latest is not None:
        if purchased.isoformat() < str(latest["purchased_on"]):
            raise ValidationError(
                f"purchase date {purchased} is before the last purchase"
                f" {latest['purchased_on']} for {vehicle_code}; purchases are chronological"
            )
        if odometer_km < int(latest["odometer_km"]):
            raise ValidationError(
                f"odometer {odometer_km} is below the last reading"
                f" {latest['odometer_km']} for {vehicle_code}"
            )
    cursor = db.execute(
        "INSERT INTO fuel_purchases (code, vehicle_id, purchased_on, litres_milli,"
        " cost_cents, odometer_km, station, full_tank, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            vehicle["id"],
            purchased.isoformat(),
            litres_milli,
            cost_cents,
            odometer_km,
            v.optional_text(station, "station", 200),
            1 if full_tank else 0,
            actor,
            utc_now(),
        ),
    )
    purchase_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "fuel.purchase",
        "fuel_purchase",
        purchase_id,
        {"code": code, "vehicle": vehicle_code, "full_tank": full_tank},
    )
    return get_purchase(db, code)


def get_purchase(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT f.*, v.code AS vehicle_code FROM fuel_purchases f"
        " JOIN vehicles v ON v.id = f.vehicle_id WHERE f.code = ?",
        code,
        "fuel purchase",
        "fuel purchase code",
    )


def list_purchases(db: Database, vehicle_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    rows = list_coded(db, "fuel_purchases", limit)
    result = [get_purchase(db, str(row["code"])) for row in rows]
    if vehicle_code is not None:
        get_vehicle(db, vehicle_code)
        result = [row for row in result if row["vehicle_code"] == vehicle_code]
    result.sort(
        key=lambda row: (str(row["vehicle_code"]), str(row["purchased_on"]), int(row["id"]))
    )
    return result[:limit]


def _vehicle_purchases(db: Database, vehicle_code: str) -> list[Row]:
    vehicle = get_vehicle(db, vehicle_code)
    return db.query(
        "SELECT f.*, v.code AS vehicle_code FROM fuel_purchases f"
        " JOIN vehicles v ON v.id = f.vehicle_id WHERE f.vehicle_id = ?"
        " ORDER BY f.purchased_on, f.odometer_km, f.id",
        (vehicle["id"],),
    )


def consumption_segments(db: Database, vehicle_code: str) -> list[dict[str, Any]]:
    """Full-tank to full-tank consumption segments for one vehicle.

    The opening full tank's own litres are excluded (they replaced
    fuel burned before the segment); every purchase after it, up to
    and including the closing full tank, is counted.
    """
    purchases = _vehicle_purchases(db, vehicle_code)
    segments: list[dict[str, Any]] = []
    opening: Row | None = None
    litres = 0
    cost = 0
    fills = 0
    for purchase in purchases:
        if opening is None:
            if purchase["full_tank"]:
                opening = purchase
            continue
        litres += int(purchase["litres_milli"])
        cost += int(purchase["cost_cents"])
        fills += 1
        if not purchase["full_tank"]:
            continue
        distance = int(purchase["odometer_km"]) - int(opening["odometer_km"])
        if distance > 0:
            segments.append(
                {
                    "vehicle_code": vehicle_code,
                    "from_code": opening["code"],
                    "to_code": purchase["code"],
                    "from_on": opening["purchased_on"],
                    "to_on": purchase["purchased_on"],
                    "distance_km": distance,
                    "litres_milli": litres,
                    "cost_cents": cost,
                    "fills": fills,
                    "litres_per_100km_milli": litres * 100 // distance,
                    "cost_milli_cents_per_km": cost * 1000 // distance,
                }
            )
        opening = purchase
        litres = 0
        cost = 0
        fills = 0
    return segments


def consumption_summary(db: Database, vehicle_code: str) -> dict[str, Any]:
    """Weighted consumption over all measurable segments of a vehicle."""
    segments = consumption_segments(db, vehicle_code)
    distance = sum(int(segment["distance_km"]) for segment in segments)
    litres = sum(int(segment["litres_milli"]) for segment in segments)
    cost = sum(int(segment["cost_cents"]) for segment in segments)
    purchases = _vehicle_purchases(db, vehicle_code)
    return {
        "vehicle_code": vehicle_code,
        "segments": len(segments),
        "distance_km": distance,
        "litres_milli": litres,
        "cost_cents": cost,
        "litres_per_100km_milli": litres * 100 // distance if distance else None,
        "cost_milli_cents_per_km": cost * 1000 // distance if distance else None,
        "purchases": len(purchases),
        "full_tanks": sum(1 for purchase in purchases if purchase["full_tank"]),
    }


def _median(values: list[int]) -> int:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) // 2


def anomalies(
    db: Database,
    vehicle_code: str | None = None,
    threshold_bps: int = 2000,
    min_prior_segments: int = 3,
) -> list[dict[str, Any]]:
    """Segments burning far more than the vehicle's own rolling median.

    A segment is flagged when its consumption exceeds the median of
    all earlier segments by more than ``threshold_bps``. Early
    segments have no trustworthy baseline and are never flagged;
    ``min_prior_segments`` is how much history a judgement needs.
    """
    v.require_int(threshold_bps, "threshold bps", 0, 100_000)
    v.require_int(min_prior_segments, "minimum prior segments", 1, 100)
    if vehicle_code is not None:
        codes = [str(get_vehicle(db, vehicle_code)["code"])]
    else:
        codes = [
            str(row["code"])
            for row in db.query(
                "SELECT DISTINCT v.code FROM vehicles v"
                " JOIN fuel_purchases f ON f.vehicle_id = v.id ORDER BY v.code"
            )
        ]
    flagged: list[dict[str, Any]] = []
    for code in codes:
        history: list[int] = []
        for segment in consumption_segments(db, code):
            rate = int(segment["litres_per_100km_milli"])
            if len(history) >= min_prior_segments:
                median = _median(history)
                if median > 0 and rate * 10000 > median * (10000 + threshold_bps):
                    flagged.append(
                        {
                            **segment,
                            "median_litres_per_100km_milli": median,
                            "excess_bps": (rate - median) * 10000 // median,
                            "threshold_bps": threshold_bps,
                            "prior_segments": len(history),
                        }
                    )
            history.append(rate)
    return flagged


def monthly_summary(
    db: Database, period_start: str, period_end: str, vehicle_code: str | None = None
) -> list[dict[str, Any]]:
    """Purchases, litres and spend by vehicle and calendar month."""
    start, end = v.parse_period(period_start, period_end)
    if vehicle_code is not None:
        get_vehicle(db, vehicle_code)
    rows = db.query(
        "SELECT v.code AS vehicle_code, substr(f.purchased_on, 1, 7) AS month,"
        " COUNT(*) AS purchases, SUM(f.litres_milli) AS litres_milli,"
        " SUM(f.cost_cents) AS cost_cents, SUM(f.full_tank) AS full_tanks"
        " FROM fuel_purchases f JOIN vehicles v ON v.id = f.vehicle_id"
        " WHERE f.purchased_on BETWEEN ? AND ? AND (? IS NULL OR v.code = ?)"
        " GROUP BY v.id, month ORDER BY month, v.code",
        (start.isoformat(), end.isoformat(), vehicle_code, vehicle_code),
    )
    return [
        {
            **row,
            "price_milli_cents_per_litre": (
                int(row["cost_cents"]) * 1_000_000 // int(row["litres_milli"])
            ),
        }
        for row in rows
    ]
