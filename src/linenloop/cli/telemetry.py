"""Telemetry command groups: meters, load plans and KPI dashboard."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import kpi, load_optimisation, plant_balancing, telemetry
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required
int_arg = c.integer


def _register_meters(groups: SubParsers) -> None:
    group = c.add_group(groups, "meter", "utility meters and readings")
    c.leaves(
        group,
        (
            "add",
            "add a meter",
            lambda db, a: (
                telemetry.add_meter(db, c.actor_from(a), a.code, a.kind, a.plant, a.machine),
                0,
            ),
            (req("--code"), req("--kind"), "--plant", "--machine"),
        ),
        (
            "reading",
            "record a cumulative reading (milli-units)",
            lambda db, a: (
                telemetry.record_reading(
                    db, c.actor_from(a), a.code, a.at, a.cumulative_milli, a.note
                ),
                0,
            ),
            ("code", req("--at"), int_arg("--cumulative-milli"), c.defaulted("--note", "")),
        ),
        (
            "consumption",
            "metered delta over a window",
            lambda db, a: (telemetry.consumption(db, a.code, a.start, a.end), 0),
            ("code", req("--start"), req("--end")),
        ),
        (
            "set-rate",
            "set a utility rate (millicents per unit)",
            lambda db, a: (
                telemetry.set_utility_rate(
                    db, c.actor_from(a), a.kind, a.millicents_per_unit, a.effective_from, a.plant
                ),
                0,
            ),
            (req("--kind"), int_arg("--millicents-per-unit"), req("--effective-from"), "--plant"),
        ),
        (
            "batch",
            "record measured batch consumption (milli-units)",
            lambda db, a: (
                telemetry.record_batch_metering(
                    db, c.actor_from(a), a.batch, a.kind, a.quantity_milli, a.on, a.meter
                ),
                0,
            ),
            (req("--batch"), req("--kind"), int_arg("--quantity-milli"), req("--on"), "--meter"),
        ),
        (
            "allocate",
            "allocate a meter window across finished batches",
            lambda db, a: (
                telemetry.allocate_meter_to_batches(db, c.actor_from(a), a.code, a.start, a.end),
                0,
            ),
            ("code", req("--start"), req("--end")),
        ),
        (
            "batch-cost",
            "utility cost of one batch",
            lambda db, a: (telemetry.batch_cost(db, a.batch), 0),
            (req("--batch"),),
        ),
    )
    c.list_leaf(
        group,
        "list meters",
        lambda db, a: (telemetry.list_meters(db, a.plant, a.kind, a.limit), 0),
        "--plant",
        "--kind",
    )
    c.show_leaf(group, "meter", telemetry.get_meter)
    c.period_leaf(
        group, "intensity", "utility intensity by plant and kind", telemetry.intensity_report
    )


def _register_load_plans(groups: SubParsers) -> None:
    group = c.add_group(groups, "load-plan", "wash-load optimisation")
    c.leaves(
        group,
        (
            "create",
            "plan queued batches into machine loads",
            lambda db, a: (
                load_optimisation.create_load_plan(
                    db, c.actor_from(a), a.code, a.plant, a.planned_for
                ),
                0,
            ),
            (req("--code"), req("--plant"), req("--planned-for")),
        ),
        (
            "queued",
            "queued batches as optimisation jobs",
            lambda db, a: (
                [
                    {"job_code": job.code, "program": job.program, "weight_grams": job.weight_grams}
                    for job in load_optimisation.queued_jobs(db, a.plant)
                ],
                0,
            ),
            ("--plant",),
        ),
    )
    c.show_leaf(group, "load plan", load_optimisation.get_load_plan)
    c.leaf(
        group,
        "balance",
        "propose plant assignments for queued batches",
        lambda db, a: (plant_balancing.balance_report(db), 0),
    )


def _register_kpi(groups: SubParsers) -> None:
    group = c.add_group(groups, "kpi", "KPI dashboard and snapshots")
    c.period_leaf(group, "dashboard", "dashboard for a period", kpi.dashboard)
    c.leaves(
        group,
        (
            "compare",
            "compare two periods",
            lambda db, a: (
                kpi.compare(db, a.period_start, a.period_end, a.prior_start, a.prior_end),
                0,
            ),
            (req("--period-start"), req("--period-end"), req("--prior-start"), req("--prior-end")),
        ),
        (
            "snapshot",
            "freeze a period dashboard",
            lambda db, a: (
                kpi.snapshot_kpi(db, c.actor_from(a), a.code, a.period_start, a.period_end),
                0,
            ),
            (req("--code"), req("--period-start"), req("--period-end")),
        ),
    )
    c.list_leaf(group, "list KPI snapshots", lambda db, a: (kpi.list_snapshots(db, a.limit), 0))
    c.show_leaf(group, "KPI snapshot", kpi.get_snapshot)


def register(groups: SubParsers) -> None:
    _register_meters(groups)
    _register_load_plans(groups)
    _register_kpi(groups)
