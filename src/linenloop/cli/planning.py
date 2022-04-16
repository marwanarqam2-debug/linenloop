"""Planning command groups: wash schedules, forecasts, generation."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import demand, wash_planning
from linenloop.cli.common import (
    actor_from,
    add_group,
    defaulted,
    flag,
    integer,
    leaf,
    register_code_verbs,
    required,
)
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _register_schedule(groups: SubParsers) -> None:
    schedule = add_group(groups, "schedule", "wash schedule runs")
    leaf(
        schedule,
        "create",
        "plan queued batches onto machines for a horizon",
        lambda db, a: (
            wash_planning.create_schedule(
                db, actor_from(a), a.code, a.horizon_start, a.horizon_end, a.plant
            ),
            0,
        ),
        required("--code"),
        required("--horizon-start"),
        required("--horizon-end"),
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

    leaf(
        schedule,
        "preview",
        "compute a schedule without saving it",
        preview,
        required("--horizon-start"),
        required("--horizon-end"),
        "--plant",
    )
    leaf(
        schedule,
        "list",
        "list schedule runs",
        lambda db, a: (wash_planning.list_schedules(db, a.status, a.limit), 0),
        "--status",
        integer("--limit", 500),
    )
    leaf(
        schedule,
        "show",
        "show one schedule",
        lambda db, a: (wash_planning.get_schedule(db, a.code), 0),
        "code",
    )
    leaf(
        schedule,
        "assignments",
        "list batch assignments with lateness",
        lambda db, a: (wash_planning.list_assignments(db, a.code), 0),
        "code",
    )
    register_code_verbs(schedule, "schedule", (("apply", wash_planning.apply_schedule),))


def _register_forecast(groups: SubParsers) -> None:
    forecast = add_group(groups, "forecast", "demand forecasts and par advice")
    leaf(
        forecast,
        "create",
        "forecast an item's demand on a contract",
        lambda db, a: (
            demand.create_forecast_run(
                db, actor_from(a), a.code, a.contract, a.item, a.horizon_days, a.lookback_days
            ),
            0,
        ),
        required("--code"),
        required("--contract"),
        required("--item"),
        integer("--horizon-days", 14),
        integer("--lookback-days", 180),
    )
    leaf(
        forecast,
        "list",
        "list forecast runs",
        lambda db, a: (demand.list_forecast_runs(db, a.contract, a.limit), 0),
        "--contract",
        integer("--limit", 500),
    )
    leaf(
        forecast,
        "show",
        "show one forecast run",
        lambda db, a: (demand.get_forecast_run(db, a.code), 0),
        "code",
    )
    leaf(
        forecast,
        "lines",
        "daily forecast points with intervals",
        lambda db, a: (demand.list_forecast_lines(db, a.code), 0),
        "code",
    )
    leaf(
        forecast,
        "par-advice",
        "recommended par per contract line",
        lambda db, a: (
            demand.par_advice(db, a.contract, a.lead_days, a.service_level, a.lookback_days),
            0,
        ),
        required("--contract"),
        integer("--lead-days", 3),
        integer("--service-level", 95),
        integer("--lookback-days", 180),
    )
    leaf(
        forecast,
        "backtest",
        "score the forecast on held-out history",
        lambda db, a: (
            demand.forecast_backtest(db, a.contract, a.item, a.horizon_days, a.lookback_days),
            0,
        ),
        required("--contract"),
        required("--item"),
        integer("--horizon-days", 7),
        integer("--lookback-days", 180),
    )


def _register_generation(groups: SubParsers) -> None:
    planning = add_group(groups, "planning", "recurring delivery generation")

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
        result = demand.generate_recurring(db, actor_from(a), a.start, a.end, a.contract)
        return result, 1 if result["skipped"] else 0

    leaf(
        planning,
        "generate-deliveries",
        "create recurring deliveries for a window",
        generate,
        required("--start"),
        required("--end"),
        "--contract",
        flag("--preview", "show the plan without creating deliveries"),
    )


def _register_calendars(groups: SubParsers) -> None:
    calendar = add_group(groups, "calendar", "machine shifts and blackouts")
    leaf(
        calendar,
        "shift",
        "set a machine's shift for named weekdays",
        lambda db, a: (
            wash_planning.set_machine_shift(
                db, actor_from(a), a.machine, a.weekdays, a.start, a.end
            ),
            0,
        ),
        required("--machine"),
        required("--weekdays"),
        required("--start"),
        required("--end"),
    )
    leaf(
        calendar,
        "shifts",
        "list a machine's shifts",
        lambda db, a: (wash_planning.list_machine_shifts(db, a.machine), 0),
        required("--machine"),
    )
    leaf(
        calendar,
        "blackout",
        "record a machine blackout window",
        lambda db, a: (
            wash_planning.add_machine_blackout(
                db, actor_from(a), a.machine, a.starts_at, a.ends_at, a.reason
            ),
            0,
        ),
        required("--machine"),
        required("--starts-at"),
        required("--ends-at"),
        defaulted("--reason", ""),
    )
    leaf(
        calendar,
        "blackouts",
        "list a machine's blackouts",
        lambda db, a: (wash_planning.list_machine_blackouts(db, a.machine), 0),
        required("--machine"),
    )


def register(groups: SubParsers) -> None:
    _register_schedule(groups)
    _register_forecast(groups)
    _register_generation(groups)
    _register_calendars(groups)
