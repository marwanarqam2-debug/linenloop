"""Spare-parts criticality and min/max optimisation.

ABC says where the money moves; VED says what stops the plant. A
cheap vital seal (CV) deserves more availability than an expensive
desirable panel (AD), so the matrix -- not value alone -- sets the
service level and review cadence. Each spare profile carries the
cost inputs (unit cost, holding rate, stockout cost per unit short)
that let the optimisation report price a min/max band honestly:
holding cost of average stock against expected stockout cost from
the normal loss function. Recommendations are advisory until
``apply_min_max`` writes them to the profile and the consumable's
reorder level/safety stock, where the existing reorder report and
purchase planning pick them up.
"""

from __future__ import annotations

from datetime import date
from typing import cast

from linenloop import sourcing_common as common
from linenloop import sourcing_math as maths
from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.cycle_counting import classify_abc
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.suppliers import cheapest_source

_SELECT = (
    "SELECT sp.*, c.code AS consumable_code, c.name AS consumable_name, c.unit,"
    " c.category, c.reorder_level, c.safety_stock"
    " FROM spare_profiles sp JOIN consumables c ON c.id = sp.consumable_id"
)


@mutation
def set_profile(
    db: Database,
    actor: str,
    consumable_code: str,
    criticality: str,
    lead_time_days: int = 7,
    unit_cost_cents: int = 0,
    holding_rate_bps: int = 2000,
    stockout_cost_cents: int = 0,
    service_level_percent: int | None = None,
    review_days: int | None = None,
    notes: str = "",
) -> Row:
    """Create or replace a spare profile; min/max survive a re-profile.

    Service level and review cadence default from the VED x ABC
    matrix cell when not stated, so classifying a part is enough to
    get a defensible policy; stating them overrides the matrix.
    """
    consumable = get_consumable(db, consumable_code)
    ved = v.require_choice(criticality, ("v", "e", "d"), "criticality").upper()
    v.require_int(unit_cost_cents, "unit cost", 0, 100000000)
    abc = _abc_by_consumable(db, date.today(), {consumable_code: unit_cost_cents}).get(
        consumable_code, "C"
    )
    policy = maths.matrix_policy(abc, ved)
    service = (
        service_level_percent
        if service_level_percent is not None
        else cast(int, policy["service_level_percent"])
    )
    maths.safety_stock(0.0, 0, service)  # validates the service level
    review = review_days if review_days is not None else cast(int, policy["review_days"])
    values = (
        ved,
        v.require_int(lead_time_days, "lead time days", 0, 365),
        v.require_int(unit_cost_cents, "unit cost", 0, 100000000),
        v.require_int(holding_rate_bps, "holding rate bps", 0, 10000),
        v.require_int(stockout_cost_cents, "stockout cost", 0, 100000000),
        service,
        v.require_int(review, "review days", 1, 366),
        v.optional_text(notes, "notes"),
        actor,
        utc_now(),
    )
    existing = db.query_one(
        "SELECT id FROM spare_profiles WHERE consumable_id = ?", (consumable["id"],)
    )
    if existing:
        db.execute(
            "UPDATE spare_profiles SET criticality = ?, lead_time_days = ?,"
            " unit_cost_cents = ?, holding_rate_bps = ?, stockout_cost_cents = ?,"
            " service_level_percent = ?, review_days = ?, notes = ?,"
            " updated_by = ?, updated_at = ? WHERE consumable_id = ?",
            (*values, consumable["id"]),
        )
        profile_id = int(existing["id"])
    else:
        cursor = db.execute(
            "INSERT INTO spare_profiles (consumable_id, criticality, lead_time_days,"
            " unit_cost_cents, holding_rate_bps, stockout_cost_cents,"
            " service_level_percent, review_days, notes, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (consumable["id"], *values),
        )
        profile_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "spare.profile",
        "spare_profile",
        profile_id,
        {"consumable": consumable_code, "criticality": ved},
    )
    return get_profile(db, consumable_code)


def get_profile(db: Database, consumable_code: str) -> Row:
    consumable = get_consumable(db, consumable_code)
    row = db.query_one(f"{_SELECT} WHERE sp.consumable_id = ?", (consumable["id"],))
    if row is None:
        raise NotFoundError(f"no spare profile for {consumable_code}")
    return row


def list_profiles(db: Database, criticality: str | None = None) -> list[Row]:
    if criticality is not None:
        criticality = v.require_choice(criticality, ("v", "e", "d"), "criticality").upper()
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR sp.criticality = ?) ORDER BY c.code",
        (criticality, criticality),
    )


def _abc_by_consumable(
    db: Database, as_of: date, cost_overrides: dict[str, int] | None = None
) -> dict[str, str]:
    """ABC class per consumable from a year of issues at profile/cheapest cost."""
    usage = common.usage_by_consumable(db, as_of, 365)
    profiles = {
        int(row["consumable_id"]): int(row["unit_cost_cents"])
        for row in db.query("SELECT consumable_id, unit_cost_cents FROM spare_profiles")
    }
    offers = common.cheapest_offers(db)
    values: dict[str, int] = {}
    for consumable in db.query(
        "SELECT id, code FROM consumables WHERE status = 'active' ORDER BY code"
    ):
        consumable_id = int(consumable["id"])
        _mean, _stddev, total = usage.get(consumable_id, (0.0, 0.0, 0))
        unit_cost = (cost_overrides or {}).get(
            str(consumable["code"]), profiles.get(consumable_id, 0)
        )
        if not unit_cost and consumable_id in offers:
            offer = offers[consumable_id]
            unit_cost = int(offer["unit_price_cents"]) // int(offer["pack_quantity"])
        values[str(consumable["code"])] = total * unit_cost
    return {item.item_code: item.abc_class for item in classify_abc(values)}


def criticality_matrix(db: Database, as_of: str | None = None) -> list[Row]:
    """Every profiled spare in its VED x ABC cell with the cell policy."""
    on = v.parse_date(as_of, "as-of date") if as_of else date.today()
    abc = _abc_by_consumable(db, on)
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
    band = maths.min_max(
        mean,
        stddev,
        int(profile["lead_time_days"]),
        int(profile["review_days"]),
        int(profile["service_level_percent"]),
    )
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
        band = maths.min_max(
            mean,
            stddev,
            int(profile["lead_time_days"]),
            int(profile["review_days"]),
            int(profile["service_level_percent"]),
        )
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
