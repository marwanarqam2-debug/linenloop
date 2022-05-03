"""Planning command groups: wash schedules, forecasts, generation."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import demand, wash_planning
from linenloop.cli import common as c
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _register_schedule(groups: SubParsers) -> None:
    schedule = c.add_group(groups, "schedule", "wash schedule runs")
    c.leaf(
        schedule,
        "create",
        "plan queued batches onto machines for a horizon",
        lambda db, a: (
            wash_planning.create_schedule(
                db, c.actor_from(a), a.code, a.horizon_start, a.horizon_end, a.plant
            ),
            0,
        ),
        c.required("--code"),
        c.required("--horizon-start"),
        c.required("--horizon-end"),
        "--plant",
    )

    def preview(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        result = wash_planning.preview_schedule(db, a.horizon_start, a.horizon_end, a.plant)
        rows = [
            {
                "batch_code": item.job_code,
                "machine_code": item.machine_code,
                "starts_at": item.starts_at.isoformat(timespec="minutes"),
                "ends_at": item.ends_at.isoformat(timespec="minutes"),
                "changeover_minutes": item.changeover_minutes,
                "late_minutes": item.late_minutes,
            }
            for item in result.assignments
        ]
        rows += [
            {"batch_code": item.job_code, "unscheduled": item.reason} for item in result.unscheduled
        ]
        return rows, 1 if result.unscheduled or result.late_jobs else 0

    c.leaf(
        schedule,
        "preview",
        "compute a schedule without saving it",
        preview,
        c.required("--horizon-start"),
        c.required("--horizon-end"),
        "--plant",
    )
    c.leaf(
        schedule,
        "list",
        "list schedule runs",
        lambda db, a: (wash_planning.list_schedules(db, a.status, a.limit), 0),
        "--status",
        c.integer("--limit", 500),
    )
    c.leaf(
        schedule,
        "show",
        "show one schedule",
        lambda db, a: (wash_planning.get_schedule(db, a.code), 0),
        "code",
    )
    c.leaf(
        schedule,
        "assignments",
        "list batch assignments with lateness",
        lambda db, a: (wash_planning.list_assignments(db, a.code), 0),
        "code",
    )
    c.register_code_verbs(schedule, "schedule", (("apply", wash_planning.apply_schedule),))


def _register_forecast(groups: SubParsers) -> None:
    forecast = c.add_group(groups, "forecast", "demand forecasts and par advice")
    c.leaf(
        forecast,
        "create",
        "forecast an item's demand on a contract",
        lambda db, a: (
            demand.create_forecast_run(
                db, c.actor_from(a), a.code, a.contract, a.item, a.horizon_days, a.lookback_days
            ),
            0,
        ),
        c.required("--code"),
        c.required("--contract"),
        c.required("--item"),
        c.integer("--horizon-days", 14),
        c.integer("--lookback-days", 180),
    )
    c.leaf(
        forecast,
        "list",
        "list forecast runs",
        lambda db, a: (demand.list_forecast_runs(db, a.contract, a.limit), 0),
        "--contract",
        c.integer("--limit", 500),
    )
    c.leaf(
        forecast,
        "show",
        "show one forecast run",
        lambda db, a: (demand.get_forecast_run(db, a.code), 0),
        "code",
    )
    c.leaf(
        forecast,
        "lines",
        "daily forecast points with intervals",
        lambda db, a: (demand.list_forecast_lines(db, a.code), 0),
        "code",
    )
    c.leaf(
        forecast,
        "par-advice",
        "recommended par per contract line",
        lambda db, a: (
            demand.par_advice(db, a.contract, a.lead_days, a.service_level, a.lookback_days),
            0,
        ),
        c.required("--contract"),
        c.integer("--lead-days", 3),
        c.integer("--service-level", 95),
        c.integer("--lookback-days", 180),
    )
    c.leaf(
        forecast,
        "backtest",
        "score the forecast on held-out history",
        lambda db, a: (
            demand.forecast_backtest(db, a.contract, a.item, a.horizon_days, a.lookback_days),
            0,
        ),
        c.required("--contract"),
        c.required("--item"),
        c.integer("--horizon-days", 7),
        c.integer("--lookback-days", 180),
    )


def _register_generation(groups: SubParsers) -> None:
    planning = c.add_group(groups, "planning", "recurring delivery generation")

    def generate(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        if a.preview:
            plan = demand.plan_recurring(db, a.start, a.end, a.contract)
            rows = [
                {
                    "code": delivery.code,
                    "contract_code": delivery.contract_code,
                    "scheduled_on": delivery.scheduled_on.isoformat(),
                    "lines": len(delivery.lines),
                    "pieces": sum(line.quantity for line in delivery.lines),
                }
                for delivery in plan.deliveries
            ]
            rows += [
                {
                    "contract_code": skip.contract_code,
                    "scheduled_on": skip.scheduled_on.isoformat(),
                    "skipped": skip.reason,
                }
                for skip in plan.skipped
            ]
            return rows, 1 if plan.skipped else 0
        result = demand.generate_recurring(db, c.actor_from(a), a.start, a.end, a.contract)
        return result, 1 if result["skipped"] else 0

    c.leaf(
        planning,
        "generate-deliveries",
        "create recurring deliveries for a window",
        generate,
        c.required("--start"),
        c.required("--end"),
        "--contract",
        c.flag("--preview", "show the plan without creating deliveries"),
    )


def _register_calendars(groups: SubParsers) -> None:
    calendar = c.add_group(groups, "calendar", "machine shifts and blackouts")
    c.leaf(
        calendar,
        "shift",
        "set a machine's shift for named weekdays",
        lambda db, a: (
            wash_planning.set_machine_shift(
                db, c.actor_from(a), a.machine, a.weekdays, a.start, a.end
            ),
            0,
        ),
        c.required("--machine"),
        c.required("--weekdays"),
        c.required("--start"),
        c.required("--end"),
    )
    c.leaf(
        calendar,
        "shifts",
        "list a machine's shifts",
        lambda db, a: (wash_planning.list_machine_shifts(db, a.machine), 0),
        c.required("--machine"),
    )
    c.leaf(
        calendar,
        "blackout",
        "record a machine blackout window",
        lambda db, a: (
            wash_planning.add_machine_blackout(
                db, c.actor_from(a), a.machine, a.starts_at, a.ends_at, a.reason
            ),
            0,
        ),
        c.required("--machine"),
        c.required("--starts-at"),
        c.required("--ends-at"),
        c.defaulted("--reason", ""),
    )
    c.leaf(
        calendar,
        "blackouts",
        "list a machine's blackouts",
        lambda db, a: (wash_planning.list_machine_blackouts(db, a.machine), 0),
        c.required("--machine"),
    )


def register(groups: SubParsers) -> None:
    _register_schedule(groups)
    _register_forecast(groups)
    _register_generation(groups)
    _register_calendars(groups)
