"""Fleet running costs: fuel plus maintenance, per vehicle and fleet.

Fuel and maintenance each report their own spend; the question a
fleet manager actually asks -- what does each van cost per kilometre
all-in, and which one is eating the budget -- needs both, over a
shared distance. Distance is the odometer span across every reading
the period holds (fuel purchases and maintenance events alike),
because either source alone understates how far the vehicle went.

A vehicle with spend but no span (one reading, or readings that do
not move) reports its rate as ``None`` rather than a fabricated
figure, and a vehicle with neither spend nor readings is listed as
idle so a forgotten van is visible instead of absent.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database


def _vehicle_rows(db: Database, start: str, end: str) -> list[dict[str, Any]]:
    return db.query(
        "SELECT v.code AS vehicle_code, v.status AS vehicle_status,"
        " (SELECT COALESCE(SUM(f.cost_cents), 0) FROM fuel_purchases f"
        "   WHERE f.vehicle_id = v.id AND f.purchased_on BETWEEN ? AND ?)"
        "   AS fuel_cents,"
        " (SELECT COALESCE(SUM(f.litres_milli), 0) FROM fuel_purchases f"
        "   WHERE f.vehicle_id = v.id AND f.purchased_on BETWEEN ? AND ?)"
        "   AS litres_milli,"
        " (SELECT COUNT(*) FROM fuel_purchases f"
        "   WHERE f.vehicle_id = v.id AND f.purchased_on BETWEEN ? AND ?)"
        "   AS fuel_purchases,"
        " (SELECT COALESCE(SUM(e.cost_cents), 0)"
        "   FROM vehicle_maintenance_events e"
        "   WHERE e.vehicle_id = v.id AND e.performed_on BETWEEN ? AND ?)"
        "   AS maintenance_cents,"
        " (SELECT COALESCE(SUM(e.downtime_hours), 0)"
        "   FROM vehicle_maintenance_events e"
        "   WHERE e.vehicle_id = v.id AND e.performed_on BETWEEN ? AND ?)"
        "   AS downtime_hours,"
        " (SELECT COUNT(*) FROM vehicle_maintenance_events e"
        "   WHERE e.vehicle_id = v.id AND e.performed_on BETWEEN ? AND ?)"
        "   AS maintenance_events,"
        " (SELECT MIN(reading) FROM ("
        "     SELECT f.odometer_km AS reading FROM fuel_purchases f"
        "      WHERE f.vehicle_id = v.id AND f.purchased_on BETWEEN ? AND ?"
        "     UNION ALL"
        "     SELECT e.odometer_km FROM vehicle_maintenance_events e"
        "      WHERE e.vehicle_id = v.id AND e.performed_on BETWEEN ? AND ?"
        "        AND e.odometer_km IS NOT NULL))"
        "   AS first_odometer_km,"
        " (SELECT MAX(reading) FROM ("
        "     SELECT f.odometer_km AS reading FROM fuel_purchases f"
        "      WHERE f.vehicle_id = v.id AND f.purchased_on BETWEEN ? AND ?"
        "     UNION ALL"
        "     SELECT e.odometer_km FROM vehicle_maintenance_events e"
        "      WHERE e.vehicle_id = v.id AND e.performed_on BETWEEN ? AND ?"
        "        AND e.odometer_km IS NOT NULL))"
        "   AS last_odometer_km"
        " FROM vehicles v ORDER BY v.code",
        (start, end) * 10,
    )


def fleet_cost_report(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """All-in running cost per vehicle over a period, with fleet totals.

    Rates are milli-cents per kilometre so small differences survive
    integer arithmetic. ``most_expensive`` names the vehicle with the
    highest all-in rate among those with a measurable span; it is
    ``None`` when no vehicle travelled measurably in the period.
    """
    start, end = v.parse_period(period_start, period_end)
    vehicles: list[dict[str, Any]] = []
    for row in _vehicle_rows(db, start.isoformat(), end.isoformat()):
        fuel_cents = int(row["fuel_cents"])
        maintenance_cents = int(row["maintenance_cents"])
        total_cents = fuel_cents + maintenance_cents
        first = row["first_odometer_km"]
        last = row["last_odometer_km"]
        span = int(last) - int(first) if first is not None and last is not None else 0
        vehicles.append(
            {
                "vehicle_code": row["vehicle_code"],
                "vehicle_status": row["vehicle_status"],
                "fuel_cents": fuel_cents,
                "litres_milli": int(row["litres_milli"]),
                "fuel_purchases": int(row["fuel_purchases"]),
                "maintenance_cents": maintenance_cents,
                "maintenance_events": int(row["maintenance_events"]),
                "downtime_hours": int(row["downtime_hours"]),
                "total_cents": total_cents,
                "distance_km": span,
                "fuel_milli_cents_per_km": fuel_cents * 1000 // span if span else None,
                "maintenance_milli_cents_per_km": (
                    maintenance_cents * 1000 // span if span else None
                ),
                "total_milli_cents_per_km": total_cents * 1000 // span if span else None,
                "idle": total_cents == 0 and span == 0,
            }
        )
    rated = [row for row in vehicles if row["total_milli_cents_per_km"] is not None]
    most_expensive = (
        max(rated, key=lambda row: int(row["total_milli_cents_per_km"]))["vehicle_code"]
        if rated
        else None
    )
    fleet_distance = sum(int(row["distance_km"]) for row in vehicles)
    fleet_total = sum(int(row["total_cents"]) for row in vehicles)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "vehicles": vehicles,
        "fuel_cents": sum(int(row["fuel_cents"]) for row in vehicles),
        "maintenance_cents": sum(int(row["maintenance_cents"]) for row in vehicles),
        "total_cents": fleet_total,
        "distance_km": fleet_distance,
        "fleet_milli_cents_per_km": (
            fleet_total * 1000 // fleet_distance if fleet_distance else None
        ),
        "downtime_hours": sum(int(row["downtime_hours"]) for row in vehicles),
        "idle_vehicles": [row["vehicle_code"] for row in vehicles if row["idle"]],
        "most_expensive_vehicle": most_expensive,
    }
