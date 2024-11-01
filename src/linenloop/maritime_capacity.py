"""Maritime capacity and loss reports, and the report dispatch.

Capacity compares committed work with the stated daily capacity of
each port, station and depot over the period; losses state loss
rates in basis points of what was uplifted or delivered, by
operator. The ``negative`` flag is the exit-1 answer: over-capacity
commitments, infeasible turnarounds, or losses in the period.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database
from linenloop.maritime_common import ratio_bps
from linenloop.maritime_reports import REPORT_KINDS, overview, shortfalls


def _period(period_start: str, period_end: str) -> tuple[str, str]:
    start, end = v.parse_period(period_start, period_end)
    return start.isoformat(), end.isoformat()


def capacity(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    """Committed work vs stated capacity, per place, over the period.

    Capacity over a period is the daily capacity times the days in
    the period; commitment is the live and completed work dated in
    it. A place can be within period capacity while one day inside
    it was over -- the day-level answers live on the port, station
    and depot day functions, and infeasible turnarounds are counted
    here so the window-level problem is never hidden by the average.
    """
    start, end = _period(period_start, period_end)
    days = (v.parse_date(end, "period end") - v.parse_date(start, "period start")).days + 1
    ports = db.query(
        "SELECT p.code AS place_code, 'port' AS place_kind,"
        " p.laundry_capacity_pieces_per_day * ? AS capacity_count,"
        " COALESCE(SUM(CASE WHEN t.status IN ('planned', 'ready', 'in_progress',"
        "   'completed') THEN t.required_pieces ELSE 0 END), 0) AS committed_count,"
        " COALESCE(SUM(t.feasible = 0 AND t.status IN ('planned', 'ready',"
        "   'in_progress')), 0) AS infeasible_count"
        " FROM maritime_ports p"
        " LEFT JOIN maritime_port_calls c ON c.port_id = p.id"
        " LEFT JOIN maritime_turnarounds t ON t.port_call_id = c.id"
        "   AND substr(t.window_start, 1, 10) BETWEEN ? AND ?"
        " WHERE p.status = 'active' GROUP BY p.id ORDER BY p.code",
        (days, start, end),
    )
    stations = db.query(
        "SELECT s.code AS place_code, 'station' AS place_kind,"
        " s.daily_capacity_pieces * ? AS capacity_count,"
        " COALESCE(SUM(CASE WHEN f.status <> 'cancelled'"
        "   THEN f.uplift_count ELSE 0 END), 0) AS committed_count,"
        " 0 AS infeasible_count"
        " FROM maritime_airline_stations s"
        " LEFT JOIN maritime_blanket_programmes p ON p.station_id = s.id"
        " LEFT JOIN maritime_flight_services f ON f.programme_id = p.id"
        "   AND f.service_date BETWEEN ? AND ?"
        " WHERE s.status = 'active' GROUP BY s.id ORDER BY s.code",
        (days, start, end),
    )
    depots = db.query(
        "SELECT d.code AS place_code, 'depot' AS place_kind,"
        " d.capacity_sets_per_day * ? AS capacity_count,"
        " COALESCE(SUM(CASE WHEN cy.status <> 'cancelled'"
        "   THEN cy.sets_required ELSE 0 END), 0) AS committed_count,"
        " 0 AS infeasible_count"
        " FROM maritime_rail_depots d"
        " LEFT JOIN maritime_depot_cycles cy ON cy.depot_id = d.id"
        "   AND cy.cycle_date BETWEEN ? AND ?"
        " WHERE d.status = 'active' GROUP BY d.id ORDER BY d.code",
        (days, start, end),
    )
    places: list[dict[str, object]] = []
    negative = False
    for row in [*ports, *stations, *depots]:
        capacity_count = int(row["capacity_count"])
        committed = int(row["committed_count"])
        infeasible = int(row["infeasible_count"])
        over = committed > capacity_count
        negative = negative or over or infeasible > 0
        places.append(
            {
                "place_code": row["place_code"],
                "place_kind": row["place_kind"],
                "capacity_count": capacity_count,
                "committed_count": committed,
                "headroom_count": capacity_count - committed,
                "utilisation_bps": ratio_bps(committed, capacity_count),
                "infeasible_count": infeasible,
                "over_capacity": over,
            }
        )
    return {
        "period_start": start,
        "period_end": end,
        "days": days,
        "places": places,
        "negative": negative,
    }


def losses(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    """Loss by operator across flights and sleeper cycles, with rates."""
    start, end = _period(period_start, period_end)
    flight_rows = db.query(
        "SELECT p.airline AS operator, COUNT(*) AS services,"
        " COALESCE(SUM(f.uplift_count), 0) AS issued_count,"
        " COALESCE(SUM(f.loss_count), 0) AS loss_count,"
        " COALESCE(SUM(f.surplus_count), 0) AS surplus_count"
        " FROM maritime_flight_services f"
        " JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
        " WHERE f.service_date BETWEEN ? AND ? AND f.status = 'closed'"
        " GROUP BY p.airline ORDER BY p.airline",
        (start, end),
    )
    cycle_rows = db.query(
        "SELECT s.operator AS operator, COUNT(*) AS services,"
        " COALESCE(SUM(cy.sets_delivered), 0) AS issued_count,"
        " COALESCE(SUM(cy.lost_sets), 0) AS loss_count,"
        " COALESCE(SUM(cy.shortfall_sets), 0) AS surplus_count"
        " FROM maritime_depot_cycles cy"
        " JOIN maritime_sleeper_services s ON s.id = cy.service_id"
        " WHERE cy.cycle_date BETWEEN ? AND ? AND cy.status = 'closed'"
        " GROUP BY s.operator ORDER BY s.operator",
        (start, end),
    )
    operators: list[dict[str, object]] = []
    total_loss = 0
    for kind, rows in (("flight", flight_rows), ("train", cycle_rows)):
        for row in rows:
            issued = int(row["issued_count"])
            loss = int(row["loss_count"])
            total_loss += loss
            operators.append(
                {
                    "service_kind": kind,
                    "operator": row["operator"],
                    "services": int(row["services"]),
                    "issued_count": issued,
                    "loss_count": loss,
                    "loss_rate_bps": ratio_bps(loss, issued),
                }
            )
    return {
        "period_start": start,
        "period_end": end,
        "operators": operators,
        "total_loss": total_loss,
        "negative": total_loss > 0,
    }


def report(db: Database, kind: str, period_start: str, period_end: str) -> dict[str, object]:
    """Dispatch one report kind; the CLI's single grouped report leaf."""
    chosen = v.require_choice(kind, REPORT_KINDS, "report kind")
    result = {
        "overview": overview,
        "shortfalls": shortfalls,
        "capacity": capacity,
        "losses": losses,
    }[chosen](db, period_start, period_end)
    result["kind"] = chosen
    return result


__all__ = [
    "capacity",
    "losses",
    "report",
]
