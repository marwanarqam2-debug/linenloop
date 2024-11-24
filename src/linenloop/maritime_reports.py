"""Maritime reports: period overview and named shortfalls.

Every report takes its period explicitly and reconciles exactly:
charges by kind sum to the period total, and shortfall rows name
the service and the missing count across all three modes. The
``negative`` flag is the exit-1 answer. Capacity and loss reports,
plus the grouped dispatch, live in
:mod:`linenloop.maritime_capacity`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row

REPORT_KINDS = ("overview", "shortfalls", "capacity", "losses")


def _period(period_start: str, period_end: str) -> tuple[str, str]:
    start, end = v.parse_period(period_start, period_end)
    return start.isoformat(), end.isoformat()


def _scalar(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    if row is None:
        return 0
    value = next(iter(row.values()))
    return int(value) if value is not None else 0


def overview(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    """The period in one place: work, charges, feasibility and loss."""
    start, end = _period(period_start, period_end)
    turnarounds = db.query_one(
        "SELECT COUNT(*) AS planned,"
        " COALESCE(SUM(status = 'completed'), 0) AS completed,"
        " COALESCE(SUM(feasible = 0 AND status IN ('planned', 'ready', 'in_progress')), 0)"
        "   AS infeasible_live,"
        " COALESCE(SUM(required_pieces), 0) AS required_pieces,"
        " COALESCE(SUM(delivered_pieces), 0) AS delivered_pieces,"
        " COALESCE(SUM(CASE WHEN status = 'completed' THEN charge_cents ELSE 0 END), 0)"
        "   AS charge_cents"
        " FROM maritime_turnarounds"
        " WHERE substr(window_start, 1, 10) BETWEEN ? AND ?",
        (start, end),
    )
    flights = db.query_one(
        "SELECT COUNT(*) AS services,"
        " COALESCE(SUM(status = 'closed'), 0) AS closed,"
        " COALESCE(SUM(uplift_count), 0) AS uplift_count,"
        " COALESCE(SUM(return_count), 0) AS return_count,"
        " COALESCE(SUM(loss_count), 0) AS loss_count,"
        " COALESCE(SUM(CASE WHEN status = 'closed' THEN charge_cents ELSE 0 END), 0)"
        "   AS charge_cents"
        " FROM maritime_flight_services WHERE service_date BETWEEN ? AND ?"
        " AND status <> 'cancelled'",
        (start, end),
    )
    cycles = db.query_one(
        "SELECT COUNT(*) AS cycles,"
        " COALESCE(SUM(status = 'closed'), 0) AS closed,"
        " COALESCE(SUM(sets_required), 0) AS sets_required,"
        " COALESCE(SUM(sets_delivered), 0) AS sets_delivered,"
        " COALESCE(SUM(shortfall_sets), 0) AS shortfall_sets,"
        " COALESCE(SUM(lost_sets), 0) AS lost_sets,"
        " COALESCE(SUM(CASE WHEN status = 'closed' THEN charge_cents ELSE 0 END), 0)"
        "   AS charge_cents"
        " FROM maritime_depot_cycles WHERE cycle_date BETWEEN ? AND ?"
        " AND status <> 'cancelled'",
        (start, end),
    )
    calls = _scalar(
        db,
        "SELECT COUNT(*) AS n FROM maritime_port_calls"
        " WHERE substr(arrives_at, 1, 10) BETWEEN ? AND ? AND status <> 'cancelled'",
        (start, end),
    )
    billing = _scalar(
        db,
        "SELECT COALESCE(SUM(total_cents), 0) AS n FROM maritime_billing_runs"
        " WHERE status = 'finalised' AND period_start >= ? AND period_end <= ?",
        (start, end),
    )
    t = turnarounds or {}
    f = flights or {}
    c = cycles or {}
    total_charge = (
        int(t.get("charge_cents", 0))
        + int(f.get("charge_cents", 0))
        + int(c.get("charge_cents", 0))
    )
    negative = bool(
        int(t.get("infeasible_live", 0))
        or int(f.get("loss_count", 0))
        or int(c.get("shortfall_sets", 0))
        or int(c.get("lost_sets", 0))
    )
    return {
        "period_start": start,
        "period_end": end,
        "port_calls": calls,
        "turnarounds": {key: int(value) for key, value in t.items()},
        "flights": {key: int(value) for key, value in f.items()},
        "depot_cycles": {key: int(value) for key, value in c.items()},
        "charge_cents_by_kind": {
            "voyage": int(t.get("charge_cents", 0)),
            "flight": int(f.get("charge_cents", 0)),
            "train": int(c.get("charge_cents", 0)),
        },
        "total_charge_cents": total_charge,
        "finalised_billing_cents": billing,
        "negative": negative,
    }


def shortfalls(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    """Every named shortfall in the period, across all three modes."""
    start, end = _period(period_start, period_end)
    turnaround_rows = db.query(
        "SELECT t.code, 'voyage' AS service_kind, ve.code AS vessel_code,"
        " p.code AS place_code, t.window_start AS on_date,"
        " t.required_pieces AS required_count,"
        " CASE WHEN t.status = 'completed'"
        "   THEN t.required_pieces - t.delivered_pieces"
        "   ELSE t.shortfall_pieces END AS shortfall_count, t.status"
        " FROM maritime_turnarounds t"
        " JOIN maritime_port_calls c ON c.id = t.port_call_id"
        " JOIN maritime_vessels ve ON ve.id = c.vessel_id"
        " JOIN maritime_ports p ON p.id = c.port_id"
        " WHERE substr(t.window_start, 1, 10) BETWEEN ? AND ? AND ("
        "   (t.feasible = 0 AND t.status IN ('planned', 'ready', 'in_progress'))"
        "   OR (t.status = 'completed' AND t.delivered_pieces < t.required_pieces))"
        " ORDER BY t.window_start, t.code",
        (start, end),
    )
    flight_rows = db.query(
        "SELECT f.code, 'flight' AS service_kind, p.airline AS vessel_code,"
        " s.code AS place_code, f.service_date AS on_date,"
        " f.uplift_count AS required_count, f.loss_count AS shortfall_count,"
        " f.status"
        " FROM maritime_flight_services f"
        " JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
        " JOIN maritime_airline_stations s ON s.id = p.station_id"
        " WHERE f.service_date BETWEEN ? AND ?"
        " AND f.status = 'closed' AND f.loss_count > 0"
        " ORDER BY f.service_date, f.code",
        (start, end),
    )
    cycle_rows = db.query(
        "SELECT cy.code, 'train' AS service_kind, s.code AS vessel_code,"
        " d.code AS place_code, cy.cycle_date AS on_date,"
        " cy.sets_required AS required_count,"
        " cy.shortfall_sets + cy.lost_sets AS shortfall_count, cy.status"
        " FROM maritime_depot_cycles cy"
        " JOIN maritime_sleeper_services s ON s.id = cy.service_id"
        " JOIN maritime_rail_depots d ON d.id = cy.depot_id"
        " WHERE cy.cycle_date BETWEEN ? AND ? AND cy.status = 'closed'"
        " AND (cy.shortfall_sets > 0 OR cy.lost_sets > 0)"
        " ORDER BY cy.cycle_date, cy.code",
        (start, end),
    )
    rows: list[Row] = [*turnaround_rows, *flight_rows, *cycle_rows]
    return {
        "period_start": start,
        "period_end": end,
        "shortfalls": rows,
        "shortfall_count": len(rows),
        "total_shortfall": sum(int(row["shortfall_count"]) for row in rows),
        "negative": bool(rows),
    }


__all__ = [
    "REPORT_KINDS",
    "overview",
    "shortfalls",
]
