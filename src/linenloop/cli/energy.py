"""Energy command group: tariffs, load shifting, heat recovery.

Water, demand response and abatement leaves live in
:mod:`linenloop.cli.energy_ops`; both register into the one
``energy`` group. Negative answers exit 1: a tariff with coverage
gaps, a heat assessment that never pays back.
"""

from __future__ import annotations

from argparse import Namespace
from typing import TYPE_CHECKING, Any

from linenloop import heat_recovery, load_shifting, tariff_billing, tariffs
from linenloop.cli import common as c
from linenloop.cli import energy_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, num = c.required, c.integer


def _coverage(db: Database, a: Namespace) -> tuple[Any, int]:
    result = tariffs.tariff_coverage(db, a.code)
    return result, 0 if result["complete"] else 1


def _assess(db: Database, a: Namespace) -> tuple[Any, int]:
    run = heat_recovery.assess_recovery(
        db,
        c.actor_from(a),
        a.code,
        a.exchanger,
        a.hot_litres,
        a.cold_litres,
        a.hot_deci,
        a.cold_deci,
        a.operating_days,
        a.fuel_millicents,
        a.boiler_efficiency_bps,
        a.lifetime_years,
        a.discount_bps,
    )
    return run, 0 if run["payback_months"] is not None else 1


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "energy", "energy and utilities optimisation")
    c.leaves(
        group,
        (
            "tariff-add",
            "add a time-of-use tariff (draft)",
            lambda db, a: (
                tariffs.create_tariff(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.kind,
                    a.plant,
                    a.supplier,
                    a.demand_millicents,
                    a.standing_cents,
                    a.effective_from,
                    a.effective_to,
                ),
                0,
            ),
            (
                req("--code"),
                c.defaulted("--kind", "energy"),
                "--plant",
                c.defaulted("--supplier", ""),
                num("--demand-millicents", 0),
                num("--standing-cents", 0),
                c.defaulted("--effective-from", "2027-01-01"),
                "--effective-to",
            ),
        ),
        (
            "tariff-band",
            "add a priced band to a tariff",
            lambda db, a: (
                tariffs.add_band(
                    db, c.actor_from(a), a.code, a.name, a.weekdays, a.start, a.end, a.millicents
                ),
                0,
            ),
            (
                "code",
                req("--name"),
                c.defaulted("--weekdays", "daily"),
                req("--start"),
                req("--end"),
                num("--millicents"),
            ),
        ),
        (
            "tariff-bands",
            "list a tariff's bands",
            lambda db, a: (tariffs.tariff_bands(db, int(tariffs.get_tariff(db, a.code)["id"])), 0),
            ("code",),
        ),
        (
            "tariff-coverage",
            "unpriced minutes in a tariff's week (exit 1 if any)",
            _coverage,
            ("code",),
        ),
        (
            "tariff-compare",
            "bill meter history under two tariffs",
            lambda db, a: (
                tariff_billing.compare_tariffs(
                    db, c.actor_from(a), a.code, a.meter, a.tariff_a, a.tariff_b, a.start, a.end
                ),
                0,
            ),
            (
                req("--code"),
                req("--meter"),
                req("--tariff-a"),
                req("--tariff-b"),
                req("--start"),
                req("--end"),
            ),
        ),
        (
            "compare-show",
            "show one tariff comparison",
            lambda db, a: (tariff_billing.get_comparison(db, a.code), 0),
            ("code",),
        ),
        (
            "shift-plan",
            "optimise wash jobs into cheap bands",
            lambda db, a: (
                load_shifting.plan_shift(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.tariff,
                    a.planned_for,
                    a.jobs,
                    a.slot_minutes,
                    a.capacity_milli_kw,
                ),
                0,
            ),
            (
                req("--code"),
                req("--tariff"),
                req("--planned-for"),
                req("--jobs"),
                num("--slot-minutes", 15),
                ("--capacity-milli-kw", {"type": int}),
            ),
        ),
        (
            "shift-show",
            "show one shift plan with its jobs",
            lambda db, a: (load_shifting.get_shift_plan(db, a.code), 0),
            ("code",),
        ),
        (
            "heat-add",
            "add a heat exchanger",
            lambda db, a: (
                heat_recovery.add_exchanger(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.name,
                    a.kind,
                    a.effectiveness_bps,
                    a.fouling_derate_bps,
                    a.capex_cents,
                    a.annual_opex_cents,
                    a.plant,
                ),
                0,
            ),
            (
                req("--code"),
                req("--name"),
                c.defaulted("--kind", "plate"),
                num("--effectiveness-bps", 7000),
                num("--fouling-derate-bps", 0),
                num("--capex-cents", 0),
                num("--annual-opex-cents", 0),
                "--plant",
            ),
        ),
        (
            "heat-assess",
            "assess heat recovery (exit 1 if it never pays back)",
            _assess,
            (
                req("--code"),
                req("--exchanger"),
                num("--hot-litres"),
                num("--cold-litres"),
                num("--hot-deci"),
                num("--cold-deci"),
                num("--operating-days", 300),
                num("--fuel-millicents", 6000),
                num("--boiler-efficiency-bps", 8500),
                num("--lifetime-years", 15),
                num("--discount-bps", 800),
            ),
        ),
        (
            "heat-show",
            "show one heat exchanger",
            lambda db, a: (heat_recovery.get_exchanger(db, a.code), 0),
            ("code",),
        ),
        (
            "tariff-bill",
            "bill meter history under one tariff",
            lambda db, a: (tariff_billing.bill_meter(db, a.meter, a.tariff, a.start, a.end), 0),
            (req("--meter"), req("--tariff"), req("--start"), req("--end")),
        ),
        (
            "tariff-clone",
            "clone a tariff as a fresh draft",
            lambda db, a: (tariffs.clone_tariff(db, c.actor_from(a), a.code, a.new_code), 0),
            ("code", req("--new-code")),
        ),
        (
            "cheapest-window",
            "cheapest start for a constant-power block",
            lambda db, a: (
                tariff_billing.cheapest_window(
                    db, a.code, a.weekday, a.duration_minutes, a.power_milli_kw
                ),
                0,
            ),
            ("code", num("--weekday", 0), num("--duration-minutes"), num("--power-milli-kw")),
        ),
        (
            "heat-run-show",
            "show one heat recovery run",
            lambda db, a: (heat_recovery.get_recovery_run(db, a.code), 0),
            ("code",),
        ),
    )
    for verb, status in (("tariff-activate", "active"), ("tariff-retire", "retired")):
        c.leaf(
            group,
            verb,
            f"mark a tariff {status}",
            c.status_handler(tariffs.set_tariff_status, status),
            "code",
        )
    for verb, status in (
        ("heat-approve", "approved"),
        ("heat-install", "installed"),
        ("heat-retire", "retired"),
    ):
        c.leaf(
            group,
            verb,
            f"mark a heat exchanger {status}",
            c.status_handler(heat_recovery.set_exchanger_status, status),
            "code",
        )
    c.leaf(
        group,
        "tariff-list",
        "list tariffs",
        lambda db, a: (tariffs.list_tariffs(db, a.status, a.limit), 0),
        "--status",
        num("--limit", 500),
    )
    c.leaf(
        group,
        "tariff-show",
        "show one tariff",
        lambda db, a: (tariffs.get_tariff(db, a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "compare-list",
        "list tariff comparisons",
        lambda db, a: (tariff_billing.list_comparisons(db, a.limit), 0),
        num("--limit", 500),
    )
    c.leaf(
        group,
        "shift-list",
        "list shift plans",
        lambda db, a: (load_shifting.list_shift_plans(db, a.limit), 0),
        num("--limit", 500),
    )
    c.leaf(
        group,
        "heat-list",
        "list heat exchangers",
        lambda db, a: (heat_recovery.list_exchangers(db, a.status, a.limit), 0),
        "--status",
        num("--limit", 500),
    )
    c.leaf(
        group,
        "heat-runs",
        "list heat recovery runs",
        lambda db, a: (heat_recovery.list_recovery_runs(db, a.limit), 0),
        num("--limit", 500),
    )
    energy_ops.register_into(group)
