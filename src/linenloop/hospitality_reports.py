"""The hospitality digest: one operational picture across the round.

Each subsystem answers its own questions; the digest is what a
manager reads at the start of a week -- demand coming, events
holding venues, towels below par or leaking, bills unpaid, crew
short. Every figure is read from the owning module's tables, and
alerts are named rather than scored: a digest that hides which
programme is below par behind a traffic light helps nobody.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.event_billing import overdue_bills
from linenloop.event_settlement import outstanding_returns
from linenloop.occupancy_demand import plant_demand_on
from linenloop.plants import get_plant
from linenloop.towel_reports import loss_report, pool_balances


def _count(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def hospitality_digest(
    db: Database, as_of: str, horizon_days: int = 7, plant_code: str | None = None
) -> dict[str, Any]:
    day = v.parse_date(as_of, "as of")
    v.require_int(horizon_days, "horizon days", 1, 31)
    horizon_end = day + timedelta(days=horizon_days - 1)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None

    demand_pieces = 0
    demand_grams = 0
    if plant_id is not None:
        for offset in range(horizon_days):
            pieces, grams = plant_demand_on(
                db, plant_id, (day + timedelta(days=offset)).isoformat()
            )
            demand_pieces += pieces
            demand_grams += grams

    events = db.query(
        "SELECT o.code, o.event_date, o.venue, o.status, o.guests,"
        " c.code AS customer_code FROM event_orders o"
        " JOIN customers c ON c.id = o.customer_id"
        " WHERE o.event_date BETWEEN ? AND ?"
        " AND o.status IN ('confirmed', 'setup', 'in_service', 'teardown')"
        " AND (? IS NULL OR o.plant_id = ?) ORDER BY o.event_date, o.code",
        (day.isoformat(), horizon_end.isoformat(), plant_id, plant_id),
    )
    outstanding = outstanding_returns(db)
    overdue = overdue_bills(db, day.isoformat())

    programmes = db.query(
        "SELECT code FROM towel_programmes WHERE status = 'active'"
        " AND (? IS NULL OR plant_id = ?) ORDER BY code",
        (plant_id, plant_id),
    )
    below_par: list[dict[str, Any]] = []
    for programme in programmes:
        balances = pool_balances(db, str(programme["code"]))
        if balances["below_min_items"]:
            below_par.append(
                {
                    "programme_code": programme["code"],
                    "items": balances["below_min_items"],
                    "clean_total": balances["clean_total"],
                }
            )
    loss = loss_report(db, (day - timedelta(days=27)).isoformat(), day.isoformat())
    gaps = db.query(
        "SELECT spn.code AS plan_code, SUM(l.gap_staff) AS gap_staff,"
        " SUM(l.unmet_staff) AS unmet_staff FROM staffing_plans spn"
        " JOIN staffing_plan_lines l ON l.plan_id = spn.id"
        " WHERE spn.status = 'published' AND l.plan_date BETWEEN ? AND ?"
        " AND (? IS NULL OR spn.plant_id = ?)"
        " GROUP BY spn.code HAVING gap_staff > 0 OR unmet_staff > 0"
        " ORDER BY spn.code",
        (day.isoformat(), horizon_end.isoformat(), plant_id, plant_id),
    )
    alerts: list[str] = []
    if outstanding:
        alerts.append(f"{len(outstanding)} event line(s) with pieces outstanding")
    if overdue:
        alerts.append(f"{len(overdue)} overdue event bill(s)")
    if below_par:
        alerts.append(f"{len(below_par)} towel programme(s) below minimum clean")
    if loss["breaches"]:
        alerts.append(f"towel loss ceiling breached: {', '.join(loss['breaches'])}")
    if gaps:
        alerts.append(f"{len(gaps)} published staffing plan(s) short of crew")
    return {
        "as_of": day.isoformat(),
        "horizon_days": horizon_days,
        "plant_code": plant_code,
        "occupancy_demand_pieces": demand_pieces if plant_id is not None else None,
        "occupancy_demand_grams": demand_grams if plant_id is not None else None,
        "published_forecasts": _count(
            db,
            "SELECT COUNT(*) AS n FROM occupancy_forecasts WHERE status = 'published'"
            " AND period_end >= ? AND (? IS NULL OR plant_id = ?)",
            (day.isoformat(), plant_id, plant_id),
        ),
        "upcoming_events": events,
        "outstanding_event_lines": len(outstanding),
        "outstanding_pieces": sum(int(row["outstanding"]) for row in outstanding),
        "overdue_bills": len(overdue),
        "overdue_cents": sum(int(row["total_cents"]) for row in overdue),
        "towel_below_par": below_par,
        "towel_loss_breaches_28d": loss["breaches"],
        "staffing_gaps": gaps,
        "alerts": alerts,
    }
