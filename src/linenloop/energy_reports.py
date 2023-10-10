"""Energy summary: one page across tariffs, shifts, heat, water, DR.

Each figure is a plain aggregate over the persisted runs, so the
summary can always be traced back to the run that produced it.
Savings are reported as recorded (a shift plan's estimate, a heat
assessment's annual net), never re-modelled here.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.plants import get_plant
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    return sum_query(db, sql, params)


def energy_summary(db: Database) -> dict[str, Any]:
    """Headline counts and savings across the energy round."""
    return {
        "tariffs_active": _count(
            db, "SELECT COUNT(*) AS total FROM energy_tariffs WHERE status = 'active'"
        ),
        "tariffs_draft": _count(
            db, "SELECT COUNT(*) AS total FROM energy_tariffs WHERE status = 'draft'"
        ),
        "comparisons": _count(db, "SELECT COUNT(*) AS total FROM tariff_comparisons"),
        "shift_plans": _count(db, "SELECT COUNT(*) AS total FROM shift_plans"),
        "shift_savings_cents": _count(
            db, "SELECT COALESCE(SUM(savings_cents), 0) AS total FROM shift_plans"
        ),
        "heat_runs": _count(db, "SELECT COUNT(*) AS total FROM heat_recovery_runs"),
        "heat_recovered_milli_kwh": _count(
            db, "SELECT COALESCE(SUM(recovered_milli_kwh), 0) AS total FROM heat_recovery_runs"
        ),
        "heat_annual_saving_cents": _count(
            db, "SELECT COALESCE(SUM(annual_saving_cents), 0) AS total FROM heat_recovery_runs"
        ),
        "water_runs": _count(db, "SELECT COUNT(*) AS total FROM water_reuse_runs"),
        "freshwater_saved_litres": _count(
            db, "SELECT COALESCE(SUM(freshwater_saved_litres), 0) AS total FROM water_reuse_runs"
        ),
        "dr_settled": _count(
            db, "SELECT COUNT(*) AS total FROM dr_events WHERE status = 'settled'"
        ),
        "dr_net_cents": _count(
            db,
            "SELECT COALESCE(SUM(net_cents), 0) AS total FROM dr_events WHERE status = 'settled'",
        ),
        "measures": _count(db, "SELECT COUNT(*) AS total FROM abatement_measures"),
        "abatement_kg_per_year": _count(
            db,
            "SELECT COALESCE(SUM(abatement_kg_per_year), 0) AS total FROM abatement_measures"
            " WHERE status IN ('proposed', 'approved')",
        ),
    }


def savings_report(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Recorded savings whose runs were created inside a period."""
    start, end = v.parse_period(period_start, period_end)
    bounds = (start.isoformat(), end.isoformat())

    def total(table: str, column: str) -> int:
        return _count(
            db,
            f"SELECT COALESCE(SUM({column}), 0) AS total FROM {table}"  # noqa: S608
            " WHERE substr(created_at, 1, 10) BETWEEN ? AND ?",
            bounds,
        )

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "shift_savings_cents": total("shift_plans", "savings_cents"),
        "heat_annual_saving_cents": total("heat_recovery_runs", "annual_saving_cents"),
        "freshwater_saved_litres": total("water_reuse_runs", "freshwater_saved_litres"),
        "comparison_savings_cents": total("tariff_comparisons", "savings_cents"),
    }


def plant_energy_report(db: Database, plant_code: str) -> dict[str, Any]:
    """Everything energy recorded against one plant, traced to runs."""
    plant = get_plant(db, plant_code)
    plant_id = int(plant["id"])

    def scoped(sql: str) -> int:
        return _count(db, sql, (plant_id,))

    return {
        "plant_code": plant_code,
        "tariffs": scoped("SELECT COUNT(*) AS total FROM energy_tariffs WHERE plant_id = ?"),
        "heat_exchangers": scoped(
            "SELECT COUNT(*) AS total FROM heat_exchangers WHERE plant_id = ?"
        ),
        "reclaim_tanks": scoped("SELECT COUNT(*) AS total FROM reclaim_tanks WHERE plant_id = ?"),
        "dr_events": scoped("SELECT COUNT(*) AS total FROM dr_events WHERE plant_id = ?"),
        "dr_net_cents": scoped(
            "SELECT COALESCE(SUM(net_cents), 0) AS total FROM dr_events"
            " WHERE plant_id = ? AND status = 'settled'"
        ),
        "measures": scoped("SELECT COUNT(*) AS total FROM abatement_measures WHERE plant_id = ?"),
        "abatement_kg_per_year": scoped(
            "SELECT COALESCE(SUM(abatement_kg_per_year), 0) AS total FROM abatement_measures"
            " WHERE plant_id = ? AND status IN ('proposed', 'approved')"
        ),
    }
