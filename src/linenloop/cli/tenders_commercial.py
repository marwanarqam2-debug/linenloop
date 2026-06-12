"""Commercial-depth command groups beside ``tender``.

``price-experiment`` (guardrailed rate-card tests), ``margin``
(approval bands, discount authority, quote approvals), ``variation``
(contract variation orders) and ``abc`` (activity-based costing).
Registrations are tables; every rule lives in the domain modules.
Negative answers exit 1: results that are not adoptable yet, an
approval queue with exceptions waiting, variations due to apply, and
ABC reports that do not reconcile.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import price_experiment_results as pxr
from linenloop import price_experiments as px
from linenloop.cli import common as c
from linenloop.cli import tenders_abc, tenders_margin
from linenloop.cli.tenders_margin import _money

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted

__all__ = ["register"]

# Kept under its old private name: register() below (and any
# internal caller) sees the same registration entry point.
_register_margin = tenders_margin.register_margin


def _register_price_experiments(groups: SubParsers) -> None:
    group = c.add_group(groups, "price-experiment", "guardrailed price tests on rate cards")
    c.leaves(
        group,
        (
            "add",
            "register a guardrailed price experiment",
            lambda db, a: (
                px.create_price_experiment(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.control_card,
                    a.treatment_card,
                    _money(a.unit_cost, "unit cost"),
                    a.margin_floor_bps,
                    a.max_discount_bps,
                    a.item,
                    a.min_observations,
                    a.max_breaches,
                    a.max_revenue_drop_bps,
                    a.allocation_bps,
                ),
                0,
            ),
            (
                req("--code"),
                req("--control-card"),
                req("--treatment-card"),
                req("--unit-cost"),
                int_arg("--margin-floor-bps", 1500),
                int_arg("--max-discount-bps", 1000),
                "--item",
                int_arg("--min-observations", 5),
                int_arg("--max-breaches", 1),
                int_arg("--max-revenue-drop-bps", 500),
                int_arg("--allocation-bps", 5000),
            ),
        ),
        (
            "show",
            "show one price experiment",
            lambda db, a: (px.get_price_experiment(db, a.code), 0),
            ("code",),
        ),
        (
            "list",
            "list price experiments",
            lambda db, a: (px.list_price_experiments(db, a.status, a.limit), 0),
            ("--status", c.LIMIT_ARG),
        ),
        (
            "guardrails",
            "check treatment prices against floor and cap",
            lambda db, a: (
                (
                    row := px.guardrail_check(
                        db,
                        a.control_card,
                        a.treatment_card,
                        _money(a.unit_cost, "unit cost"),
                        a.margin_floor_bps,
                        a.max_discount_bps,
                        a.item,
                    )
                ),
                0 if row["passes"] else 1,
            ),
            (
                req("--control-card"),
                req("--treatment-card"),
                req("--unit-cost"),
                int_arg("--margin-floor-bps", 1500),
                int_arg("--max-discount-bps", 1000),
                "--item",
            ),
        ),
        (
            "start",
            "start a price experiment",
            lambda db, a: (
                px.set_price_experiment_status(db, c.actor_from(a), a.code, "running"),
                0,
            ),
            ("code",),
        ),
        (
            "stop",
            "stop a price experiment",
            lambda db, a: (
                px.set_price_experiment_status(db, c.actor_from(a), a.code, "stopped"),
                0,
            ),
            ("code",),
        ),
        (
            "assign",
            "assign a contract to its arm",
            lambda db, a: (px.assign_contract(db, c.actor_from(a), a.code, a.contract), 0),
            ("code", req("--contract")),
        ),
        (
            "observe",
            "record revenue/cost/pieces for an assigned contract",
            lambda db, a: (
                (
                    row := px.record_price_observation(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.contract,
                        _money(a.revenue, "revenue"),
                        _money(a.cost, "cost"),
                        a.pieces,
                        a.on,
                    )
                ),
                1 if row["breach"] else 0,
            ),
            (
                "code",
                req("--contract"),
                req("--revenue"),
                req("--cost"),
                int_arg("--pieces"),
                "--on",
            ),
        ),
        (
            "results",
            "treatment vs control (exit 1 unless adoption is supported)",
            lambda db, a: (
                (row := pxr.price_experiment_results(db, a.code)),
                0 if row["verdict"] == "adopt_supported" else 1,
            ),
            ("code",),
        ),
        (
            "observations",
            "list money observations for a price test",
            lambda db, a: (pxr.list_price_observations(db, a.code, a.variant, a.limit), 0),
            ("code", "--variant", c.LIMIT_ARG),
        ),
        (
            "decide",
            "decide adopt, reject or extend",
            lambda db, a: (pxr.decide_price_experiment(db, c.actor_from(a), a.code, a.decision), 0),
            ("code", req("--decision")),
        ),
    )


def register(groups: SubParsers) -> None:
    _register_price_experiments(groups)
    _register_margin(groups)
    tenders_abc.register_variations(groups)
    tenders_abc.register_abc(groups)
