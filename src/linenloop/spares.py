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
from linenloop.errors import NotFoundError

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
    abc = abc_by_consumable(db, date.today(), {consumable_code: unit_cost_cents}).get(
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


def abc_by_consumable(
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
