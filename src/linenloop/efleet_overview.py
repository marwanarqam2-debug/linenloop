"""Electric-fleet readiness digest: what needs an operator's eye.

Counts live EVs and chargers, infeasible charge plans still on
the board, packs whose latest health check is flagged, and
non-compliant driver assignments in the week ending ``as_of``.
``ready`` is false exactly when a plan cannot deliver its
departure charge or a pack is below the replace threshold, so
the CLI can use the negative-answer exit without re-deriving
the rule.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def efleet_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date")
    week_start = (day - timedelta(days=6)).isoformat()
    infeasible = _count(
        db,
        "SELECT COUNT(*) AS n FROM efleet_charge_plans"
        " WHERE status IN ('draft', 'confirmed') AND feasible = 0",
    )
    flagged = _count(
        db,
        "SELECT COUNT(*) AS n FROM efleet_battery_checks x"
        " WHERE x.status = 'flagged' AND x.id ="
        " (SELECT y.id FROM efleet_battery_checks y WHERE y.ev_id = x.ev_id"
        "  ORDER BY y.checked_on DESC, y.id DESC LIMIT 1)",
    )
    energy = (
        db.query_one(
            "SELECT COALESCE(SUM(energy_wh), 0) AS energy_wh,"
            " COALESCE(SUM(cost_cents), 0) AS cost_cents,"
            " COALESCE(SUM(carbon_g), 0) AS carbon_g FROM efleet_sessions"
            " WHERE status = 'completed'"
            " AND substr(started_at, 1, 10) BETWEEN ? AND ?",
            (week_start, day.isoformat()),
        )
        or {}
    )
    return {
        "as_of": day.isoformat(),
        "active_evs": _count(db, "SELECT COUNT(*) AS n FROM efleet_evs WHERE status = 'active'"),
        "active_chargers": _count(
            db, "SELECT COUNT(*) AS n FROM efleet_chargers WHERE status = 'active'"
        ),
        "active_tariffs": _count(
            db, "SELECT COUNT(*) AS n FROM efleet_tariffs WHERE status = 'active'"
        ),
        "infeasible_plans": infeasible,
        "flagged_batteries": flagged,
        "week_energy_wh": int(energy.get("energy_wh") or 0),
        "week_cost_cents": int(energy.get("cost_cents") or 0),
        "week_carbon_g": int(energy.get("carbon_g") or 0),
        "week_violations": _count(
            db,
            "SELECT COUNT(*) AS n FROM efleet_assignments"
            " WHERE status = 'recorded' AND compliant = 0"
            " AND substr(shift_start, 1, 10) BETWEEN ? AND ?",
            (week_start, day.isoformat()),
        ),
        "ready": infeasible == 0 and flagged == 0,
    }
