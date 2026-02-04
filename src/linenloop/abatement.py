"""Carbon abatement cost curves: measures ranked by cost per tonne.

Each measure annualises its capex with a capital recovery factor at
the run's discount rate (exact rational arithmetic), adds opex, and
subtracts the value of energy saved. Dividing by annual abatement
gives marginal abatement cost in cents per tonne -- negative for
measures that pay for themselves. The curve sorts ascending, walks
cumulative abatement, and reports the marginal cost at a target:
the price of the last tonne needed. Selection is greedy by MAC
until the target is met, which is optimal for the curve as drawn
(fractional measures aside, stated in the docs).
"""

from __future__ import annotations

from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.abatement_curve import (
    annual_cost_cents,
    build_curve,
    capital_recovery_cents,
    cents_per_tonne,
    interaction_adjusted,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import list_by_status

__all__ = [
    "CATEGORIES",
    "STATUSES",
    "TRANSITIONS",
    "add_measure",
    "annual_cost_cents",
    "budget_portfolio",
    "build_curve",
    "capital_recovery_cents",
    "category_summary",
    "cents_per_tonne",
    "get_curve_run",
    "get_measure",
    "interaction_adjusted",
    "list_curve_runs",
    "list_measures",
    "measures_below_price",
    "run_curve",
    "set_measure_status",
]

CATEGORIES = (
    "heat_recovery",
    "water_reuse",
    "load_shift",
    "insulation",
    "motor",
    "lighting",
    "fuel_switch",
    "process",
    "other",
)
STATUSES = ("proposed", "approved", "implemented", "rejected")
TRANSITIONS = {
    "proposed": ("approved", "rejected"),
    "approved": ("implemented", "rejected"),
    "implemented": (),
    "rejected": (),
}
_SELECT = (
    "SELECT m.*, p.code AS plant_code FROM abatement_measures m"
    " LEFT JOIN plants p ON p.id = m.plant_id"
)


@mutation
def add_measure(
    db: Database,
    actor: str,
    code: str,
    name: str,
    category: str,
    capex_cents: int,
    lifetime_years: int,
    abatement_kg_per_year: int,
    annual_opex_cents: int = 0,
    energy_saved_milli_kwh_per_year: int = 0,
    plant_code: str | None = None,
) -> Row:
    category = v.require_choice(category, CATEGORIES, "measure category")
    v.require_int(capex_cents, "capex (cents)", 0, 10**12)
    v.require_int(lifetime_years, "lifetime years", 1, 100)
    v.require_int(abatement_kg_per_year, "abatement (kg/year)", 1, 10**12)
    v.require_int(annual_opex_cents, "annual opex (cents)", 0, 10**12)
    v.require_int(energy_saved_milli_kwh_per_year, "energy saved (milli-kWh/year)", 0, 10**15)
    row_id = ec.insert_coded(
        db,
        "abatement_measures",
        "abatement measure",
        {
            "code": code,
            "plant_id": ec.plant_id_for(db, plant_code),
            "name": v.require_text(name, "measure name"),
            "category": category,
            "capex_cents": capex_cents,
            "annual_opex_cents": annual_opex_cents,
            "lifetime_years": lifetime_years,
            "abatement_kg_per_year": abatement_kg_per_year,
            "energy_saved_milli_kwh_per_year": energy_saved_milli_kwh_per_year,
            "status": "proposed",
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    ec.audit(db, actor, "abatement.measure_add", "abatement_measure", row_id, {"code": code})
    return get_measure(db, code)


def get_measure(db: Database, code: str) -> Row:
    return ec.get_coded(db, _SELECT + " WHERE m.code = ?", code, "abatement measure")


def list_measures(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    return list_by_status(db, _SELECT, "m", STATUSES, status, limit)


@mutation
def set_measure_status(db: Database, actor: str, code: str, status: str) -> Row:
    measure = get_measure(db, code)
    ec.move_status(
        db,
        actor,
        "abatement_measures",
        "abatement_measure",
        "abatement measure",
        measure,
        status,
        TRANSITIONS,
    )
    return get_measure(db, code)


@mutation
def run_curve(
    db: Database,
    actor: str,
    code: str,
    discount_bps: int = 800,
    energy_millicents_per_kwh: int = 15000,
    target_kg: int | None = None,
    include_statuses: tuple[str, ...] = ("proposed", "approved"),
) -> Row:
    """Build and persist a curve over measures in the given statuses."""
    for status in include_statuses:
        v.require_choice(status, STATUSES, "measure status")
    marks = ", ".join("?" for _ in include_statuses)
    measures = db.query(
        f"SELECT * FROM abatement_measures WHERE status IN ({marks})"  # noqa: S608
        " ORDER BY code",
        include_statuses,
    )
    if not measures:
        raise ConflictError("no abatement measures in the included statuses")
    if target_kg is not None and target_kg <= 0:
        raise ValidationError(f"target (kg) must be positive: {target_kg}")
    curve = build_curve(measures, discount_bps, energy_millicents_per_kwh, target_kg)
    run_id = ec.insert_coded(
        db,
        "abatement_curve_runs",
        "abatement curve run",
        {
            "code": code,
            "discount_bps": discount_bps,
            "energy_millicents_per_kwh": energy_millicents_per_kwh,
            "target_kg": target_kg,
            "measures_n": curve["measures_n"],
            "total_abatement_kg": curve["total_abatement_kg"],
            "negative_cost_kg": curve["negative_cost_kg"],
            "selected_kg": curve["selected_kg"],
            "selected_capex_cents": curve["selected_capex_cents"],
            "marginal_cents_per_tonne": curve["marginal_cents_per_tonne"],
            "target_reached": int(curve["target_reached"]),
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    for line in curve["lines"]:
        db.execute(
            "INSERT INTO abatement_curve_lines (run_id, measure_id, rank,"
            " annual_cost_cents, cents_per_tonne, cumulative_kg,"
            " cumulative_cost_cents, selected) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                line["measure_id"],
                line["rank"],
                line["annual_cost_cents"],
                line["cents_per_tonne"],
                line["cumulative_kg"],
                line["cumulative_cost_cents"],
                line["selected"],
            ),
        )
    ec.audit(
        db,
        actor,
        "abatement.curve",
        "abatement_curve_run",
        run_id,
        {"measures": curve["measures_n"], "target_kg": target_kg},
    )
    return get_curve_run(db, code)


def get_curve_run(db: Database, code: str) -> Row:
    run = ec.get_coded(
        db, "SELECT * FROM abatement_curve_runs WHERE code = ?", code, "abatement curve run"
    )
    run["lines"] = db.query(
        "SELECT l.*, m.code AS measure_code, m.category"
        " FROM abatement_curve_lines l"
        " JOIN abatement_measures m ON m.id = l.measure_id"
        " WHERE l.run_id = ? ORDER BY l.rank",
        (run["id"],),
    )
    return run


def list_curve_runs(db: Database, limit: int = 500) -> list[Row]:
    return ec.list_rows(db, "abatement_curve_runs", limit, None, ())


def budget_portfolio(
    measures: list[Row], budget_cents: int, discount_bps: int, energy_millicents_per_kwh: int
) -> dict[str, Any]:
    """Most abatement purchasable within a capex budget, exact DP.

    Knapsack over capex scaled to whole dollars (measures are
    capital projects; cent-level DP would be theatre). Greedy by MAC
    can strand budget on one large measure; DP cannot.
    """
    v.require_int(budget_cents, "budget (cents)", 0, 10**12)
    scale = 100
    capacity = budget_cents // scale
    if capacity > 200_000:
        raise ValidationError("budget too large for exact portfolio DP; split by plant")
    costs = [max(0, arithmetic.ceil_div(int(m["capex_cents"]), scale)) for m in measures]
    values = [int(m["abatement_kg_per_year"]) for m in measures]
    # dp[c] = (kg, chosen indices) best within c scaled dollars.
    dp: list[tuple[int, tuple[int, ...]]] = [(0, ())] * (capacity + 1)
    for index, (cost, value) in enumerate(zip(costs, values, strict=True)):
        for room in range(capacity, cost - 1, -1):
            candidate = (dp[room - cost][0] + value, (*dp[room - cost][1], index))
            if candidate[0] > dp[room][0]:
                dp[room] = candidate
    best_kg, chosen = dp[capacity]
    selected = [measures[i] for i in chosen]
    return {
        "budget_cents": budget_cents,
        "abatement_kg": best_kg,
        "capex_cents": sum(int(m["capex_cents"]) for m in selected),
        "annual_cost_cents": sum(
            annual_cost_cents(m, discount_bps, energy_millicents_per_kwh) for m in selected
        ),
        "measure_codes": [str(m["code"]) for m in selected],
    }


def measures_below_price(
    measures: list[Row],
    carbon_price_cents_per_tonne: int,
    discount_bps: int,
    energy_millicents_per_kwh: int,
) -> dict[str, Any]:
    """Abatement that beats a carbon price: the curve read horizontally."""
    curve = build_curve(measures, discount_bps, energy_millicents_per_kwh)
    below = [
        line
        for line in curve["lines"]
        if int(line["cents_per_tonne"]) <= carbon_price_cents_per_tonne
    ]
    return {
        "carbon_price_cents_per_tonne": carbon_price_cents_per_tonne,
        "measures": len(below),
        "abatement_kg": sum(int(line["abatement_kg"]) for line in below),
        "annual_cost_cents": sum(int(line["annual_cost_cents"]) for line in below),
        "measure_codes": [str(line["measure_code"]) for line in below],
    }


def category_summary(db: Database) -> list[Row]:
    """Measure count, capex and abatement by category."""
    return db.query(
        "SELECT category, COUNT(*) AS measures, SUM(capex_cents) AS capex_cents,"
        " SUM(abatement_kg_per_year) AS abatement_kg FROM abatement_measures"
        " WHERE status IN ('proposed', 'approved')"
        " GROUP BY category ORDER BY abatement_kg DESC"
    )
