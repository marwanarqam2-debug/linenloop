"""Spare-parts criticality command group."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import spares
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


def _spare_profile(db: Database, a: Args) -> Result:
    return spares.set_profile(
        db,
        c.actor_from(a),
        a.consumable,
        a.criticality,
        lead_time_days=a.lead_time_days,
        unit_cost_cents=a.unit_cost_cents,
        holding_rate_bps=a.holding_rate_bps,
        stockout_cost_cents=a.stockout_cost_cents,
        service_level_percent=a.service_level,
        review_days=a.review_days,
        notes=a.notes or "",
    ), 0


def _spare_list(db: Database, a: Args) -> Result:
    return spares.list_profiles(db, a.criticality), 0


def _spare_show(db: Database, a: Args) -> Result:
    return spares.get_profile(db, a.consumable), 0


def _spare_matrix(db: Database, a: Args) -> Result:
    return spares.criticality_matrix(db, a.as_of), 0


def _spare_recommend(db: Database, a: Args) -> Result:
    result = spares.recommend_min_max(db, a.consumable, a.as_of, a.window_days)
    return result, 1 if result["below_recommended_min"] else 0


def _spare_apply(db: Database, a: Args) -> Result:
    return spares.apply_min_max(db, c.actor_from(a), a.consumable, a.as_of, a.window_days), 0


def _spare_optimise(db: Database, a: Args) -> Result:
    rows = spares.optimisation_report(db, a.as_of, a.window_days)
    return rows, 1 if any(int(row["saving_cents_per_year"]) > 0 for row in rows) else 0


def _spare_unprofiled(db: Database, a: Args) -> Result:
    return c.negative(spares.unprofiled_spares(db))


def _spare_suggest_cost(db: Database, a: Args) -> Result:
    return spares.suggest_profile_cost(db, a.consumable), 0


def _register_spares(groups: SubParsers) -> None:
    g = c.add_group(groups, "spares", "spare-parts criticality and min/max optimisation")
    c.register_table(
        g,
        {
            "profile": (
                "set a spare's VED criticality and cost inputs",
                _spare_profile,
                (
                    req("--consumable"),
                    req("--criticality"),
                    int_arg("--lead-time-days", 7),
                    int_arg("--unit-cost-cents", 0),
                    int_arg("--holding-rate-bps", 2000),
                    int_arg("--stockout-cost-cents", 0),
                    (("--service-level",), {"type": int}),
                    (("--review-days",), {"type": int}),
                    "--notes",
                ),
            ),
            "show": ("show one spare profile", _spare_show, (req("--consumable"),)),
            "matrix": (
                "VED x ABC matrix with cell policies",
                _spare_matrix,
                ("--as-of",),
            ),
            "recommend": (
                "service-level min/max for one spare"
                " (exit 1 when stock is below the recommended min)",
                _spare_recommend,
                (req("--consumable"), "--as-of", int_arg("--window-days", 365)),
            ),
            "apply": (
                "write the recommended band to profile and consumable",
                _spare_apply,
                (req("--consumable"), "--as-of", int_arg("--window-days", 365)),
            ),
            "optimise": (
                "holding vs stockout cost, current vs recommended (exit 1 when a saving exists)",
                _spare_optimise,
                ("--as-of", int_arg("--window-days", 365)),
            ),
            "unprofiled": (
                "spare parts without a profile (exit 1 when any)",
                _spare_unprofiled,
                (),
            ),
            "suggest-cost": (
                "cheapest-offer unit cost for a new profile",
                _spare_suggest_cost,
                (req("--consumable"),),
            ),
        },
    )
    c.list_leaf(g, "list spare profiles", _spare_list, "--criticality")


def register(groups: SubParsers) -> None:
    _register_spares(groups)
