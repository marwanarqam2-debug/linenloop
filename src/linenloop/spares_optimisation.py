"""Spare criticality matrix and min/max optimisation."""

from __future__ import annotations

from datetime import date
from typing import cast

from linenloop import sourcing_common as common
from linenloop import sourcing_math as maths
from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.spares import abc_by_consumable, get_profile, list_profiles
from linenloop.suppliers import cheapest_source


def criticality_matrix(db: Database, as_of: str | None = None) -> list[Row]:
    """Every profiled spare in its VED x ABC cell with the cell policy."""
    on = v.parse_date(as_of, "as-of date") if as_of else date.today()
    abc = abc_by_consumable(db, on)
    usage = common.usage_by_consumable(db, on, 365)
    result: list[Row] = []
    for profile in list_profiles(db):
        code = str(profile["consumable_code"])
        policy = maths.matrix_policy(abc.get(code, "C"), str(profile["criticality"]))
        _mean, _stddev, total = usage.get(int(profile["consumable_id"]), (0.0, 0.0, 0))
        result.append(
            {
                "consumable_code": code,
                "criticality": profile["criticality"],
                "abc_class": policy["abc_class"],
                "cell": policy["cell"],
                "strategy": policy["strategy"],
                "policy_service_level_percent": policy["service_level_percent"],
                "service_level_percent": profile["service_level_percent"],
                "review_days": profile["review_days"],
                "annual_issued": total,
                "annual_value_cents": total * int(profile["unit_cost_cents"]),
                "min_quantity": profile["min_quantity"],
                "max_quantity": profile["max_quantity"],
            }
        )
    return sorted(result, key=lambda row: (str(row["cell"]), str(row["consumable_code"])))


def recommend_min_max(
    db: Database,
    consumable_code: str,
    as_of: str | None = None,
    window_days: int = 365,
) -> Row:
    """Service-level min/max for one profiled spare from demand variability."""
    profile = get_profile(db, consumable_code)
    on = v.parse_date(as_of, "as-of date") if as_of else date.today()
    mean, stddev, total = common.usage_by_consumable(db, on, window_days).get(
        int(profile["consumable_id"]), (0.0, 0.0, 0)
    )
    band = _band_for(profile, mean, stddev)
    on_hand = common.on_hand_by_consumable(db, None).get(int(profile["consumable_id"]), 0)
    return {
        "consumable_code": consumable_code,
        "criticality": profile["criticality"],
        "window_days": window_days,
        "total_issued": total,
        "daily_mean_milli": round(mean * 1000),
        "daily_stddev_milli": round(stddev * 1000),
        "lead_time_days": profile["lead_time_days"],
        "service_level_percent": profile["service_level_percent"],
        "lead_time_demand": band.lead_time_demand,
        "safety_stock": band.safety_stock,
        "recommended_min": band.min_quantity,
        "recommended_max": band.max_quantity,
        "current_min": profile["min_quantity"],
        "current_max": profile["max_quantity"],
        "on_hand": on_hand,
        "below_recommended_min": on_hand < band.min_quantity,
    }


@mutation
def apply_min_max(
    db: Database,
    actor: str,
    consumable_code: str,
    as_of: str | None = None,
    window_days: int = 365,
) -> Row:
    """Write the recommended band to the profile and the consumable levels."""
    recommendation = recommend_min_max(db, consumable_code, as_of, window_days)
    profile = get_profile(db, consumable_code)
    db.execute(
        "UPDATE spare_profiles SET min_quantity = ?, max_quantity = ?,"
        " updated_by = ?, updated_at = ? WHERE id = ?",
        (
            recommendation["recommended_min"],
            recommendation["recommended_max"],
            actor,
            utc_now(),
            profile["id"],
        ),
    )
    db.execute(
        "UPDATE consumables SET reorder_level = ?, safety_stock = ? WHERE id = ?",
        (
            recommendation["recommended_min"],
            recommendation["safety_stock"],
            profile["consumable_id"],
        ),
    )
    db.audit(
        actor,
        "spare.apply_min_max",
        "spare_profile",
        int(profile["id"]),
        {
            "consumable": consumable_code,
            "min": recommendation["recommended_min"],
            "max": recommendation["recommended_max"],
        },
    )
    return {**get_profile(db, consumable_code), **recommendation}


def optimisation_report(
    db: Database, as_of: str | None = None, window_days: int = 365
) -> list[Row]:
    """Holding vs stockout cost of the current band against the recommended.

    A spare whose current band was never set (or has no width) is
    priced at its current min with the recommended band width, so
    both sides share a replenishment cycle length and the comparison
    isolates the safety-stock decision instead of cycle arithmetic.
    """
    on = v.parse_date(as_of, "as-of date") if as_of else date.today()
    usage = common.usage_by_consumable(db, on, window_days)
    on_hand = common.on_hand_by_consumable(db, None)
    result: list[Row] = []
    for profile in list_profiles(db):
        consumable_id = int(profile["consumable_id"])
        mean, stddev, _total = usage.get(consumable_id, (0.0, 0.0, 0))
        band = _band_for(profile, mean, stddev)
        costs = {
            "unit_cost_cents": int(profile["unit_cost_cents"]),
            "holding_rate_bps": int(profile["holding_rate_bps"]),
            "stockout_cost_cents": int(profile["stockout_cost_cents"]),
        }
        current_min = int(profile["min_quantity"])
        current_max = int(profile["max_quantity"])
        if current_max <= current_min:
            current_max = current_min + (band.max_quantity - band.min_quantity)
        current = maths.band_cost(
            mean,
            stddev,
            int(profile["lead_time_days"]),
            current_min,
            current_max,
            **costs,
        )
        recommended = maths.band_cost(
            mean,
            stddev,
            int(profile["lead_time_days"]),
            band.min_quantity,
            band.max_quantity,
            **costs,
        )
        result.append(
            {
                "consumable_code": profile["consumable_code"],
                "criticality": profile["criticality"],
                "on_hand": on_hand.get(consumable_id, 0),
                "current_min": profile["min_quantity"],
                "current_max": profile["max_quantity"],
                "recommended_min": band.min_quantity,
                "recommended_max": band.max_quantity,
                "current_holding_cents_per_year": current.holding_cents_per_year,
                "current_stockout_cents_per_year": current.stockout_cents_per_year,
                "current_total_cents_per_year": current.total_cents_per_year,
                "recommended_holding_cents_per_year": recommended.holding_cents_per_year,
                "recommended_stockout_cents_per_year": recommended.stockout_cents_per_year,
                "recommended_total_cents_per_year": recommended.total_cents_per_year,
                "saving_cents_per_year": (
                    current.total_cents_per_year - recommended.total_cents_per_year
                ),
                "expected_shortage_per_cycle_milli": (
                    recommended.expected_shortage_per_cycle_milli
                ),
            }
        )
    return sorted(result, key=lambda row: -cast(int, row["saving_cents_per_year"]))


def unprofiled_spares(db: Database) -> list[Row]:
    """Spare-part consumables with no criticality profile yet."""
    return db.query(
        "SELECT c.code AS consumable_code, c.name, c.unit, c.reorder_level"
        " FROM consumables c LEFT JOIN spare_profiles sp ON sp.consumable_id = c.id"
        " WHERE c.category = 'spare_part' AND c.status = 'active' AND sp.id IS NULL"
        " ORDER BY c.code"
    )


def suggest_profile_cost(db: Database, consumable_code: str) -> Row:
    """Cheapest-offer unit cost as a starting point for a new profile."""
    get_consumable(db, consumable_code)
    offers = cheapest_source(db, consumable_code)
    if not offers:
        raise ConflictError(f"no active supplier lists {consumable_code}")
    offer = offers[0]
    return {
        "consumable_code": consumable_code,
        "supplier_code": offer["supplier_code"],
        "sku": offer["sku"],
        "pack_quantity": offer["pack_quantity"],
        "unit_price_cents": offer["unit_price_cents"],
        "unit_cost_cents": int(offer["unit_price_cents"]) // int(offer["pack_quantity"]),
        "lead_time_days": db.query_one(
            "SELECT lead_time_days FROM suppliers WHERE id = ?", (offer["supplier_id"],)
        )["lead_time_days"],  # type: ignore[index]
    }


def _band_for(profile: Row, mean: float, stddev: float) -> maths.MinMax:
    return maths.min_max(
        mean,
        stddev,
        int(profile["lead_time_days"]),
        int(profile["review_days"]),
        int(profile["service_level_percent"]),
    )
