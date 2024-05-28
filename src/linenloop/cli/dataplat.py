"""Report command groups: reportdef and reportsched.

Definitions and rule params arrive as JSON text (``--definition``,
``--params``) because they are nested data; parsing failures are
validation errors, and everything past parsing is validated again by
the domain against the catalogue allowlists. Exit 1 follows the house
negative-answer convention: a truncated report, a failed scheduled
run, a failing quality rule, open quarantine, or audit findings.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    report_builder,
    report_catalog,
    report_outputs,
    report_runner,
    report_schedule,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


# --- reportdef -----------------------------------------------------------


def _catalogue(db: Database, a: Args) -> Result:
    return report_catalog.catalogue_listing(a.dataset), 0


def _definition_add(db: Database, a: Args) -> Result:
    return report_builder.create_report_definition(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.dataset,
        c.json_object(a.definition, "definition"),
        owner=a.owner or "",
    ), 0


_definition_show = c.call_handler(report_builder.get_report_definition, "code")


_definitions_list = c.call_handler(
    report_builder.list_report_definitions, "dataset", "status", "owner", "limit"
)


def _definition_update(db: Database, a: Args) -> Result:
    definition = c.json_object(a.definition, "definition") if a.definition is not None else None
    return report_builder.update_report_definition(
        db, c.actor_from(a), a.code, definition=definition, name=a.name
    ), 0


def _definition_run(db: Database, a: Args) -> Result:
    result = report_runner.run_report(db, a.code)
    if a.output:
        written = report_outputs.write_output(result, a.format, a.output)
        return {**written, "code": a.code, "dataset": result["dataset"]}, (
            1 if result["truncated"] else 0
        )
    return result, 1 if result["truncated"] else 0


def _definition_adhoc(db: Database, a: Args) -> Result:
    result = report_runner.run_definition(db, a.dataset, c.json_object(a.definition, "definition"))
    return result, 1 if result["truncated"] else 0


_definition_clone = c.call_handler(
    report_builder.clone_report_definition, "code", "new_code", actor=True, kw={"name": "name"}
)


def _register_reportdef(groups: SubParsers) -> None:
    g = c.add_group(groups, "reportdef", "saved report definitions and the dataset catalogue")
    c.register_table(
        g,
        {
            "catalogue": ("list reportable datasets and columns", _catalogue, ("--dataset",)),
            "add": (
                "save a report definition (JSON)",
                _definition_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--dataset"),
                    req("--definition"),
                    "--owner",
                ),
            ),
            "show": ("show one report definition", _definition_show, ("code",)),
            "update": (
                "replace a definition and/or name (bumps version)",
                _definition_update,
                ("code", "--definition", "--name"),
            ),
            "run": (
                "run a saved report (exit 1 when truncated)",
                _definition_run,
                ("code", dft("--format", "csv"), "--output"),
            ),
            "adhoc": (
                "run an unsaved definition (exit 1 when truncated)",
                _definition_adhoc,
                (req("--dataset"), req("--definition")),
            ),
            "clone": (
                "clone a definition under a new code",
                _definition_clone,
                ("code", req("--new-code"), "--name"),
            ),
        },
    )
    c.list_leaf(g, "list report definitions", _definitions_list, "--dataset", "--status", "--owner")
    c.code_leaf(g, "retire", "retire a report definition", report_builder.retire_report_definition)
    c.code_leaf(
        g, "delete", "delete an unreferenced definition", report_builder.delete_report_definition
    )


# --- reportsched ---------------------------------------------------------


_schedule_add = c.call_handler(
    report_schedule.create_schedule,
    "code",
    "definition",
    "cadence",
    actor=True,
    kw={
        "hour": "hour",
        "weekday": "weekday",
        "day_of_month": "day_of_month",
        "format": "format",
        "recipients": "recipients",
        "now": "now",
    },
)


_schedules_list = c.call_handler(report_schedule.list_schedules, "status", "limit")


def _schedules_due(db: Database, a: Args) -> Result:
    rows = report_schedule.due_schedules(db, a.at)
    return rows, 1 if rows else 0


def _schedules_run_due(db: Database, a: Args) -> Result:
    rows = report_schedule.run_due(db, c.actor_from(a), a.at, a.output_dir)
    return rows, 1 if any(row["status"] == "failed" for row in rows) else 0


_schedule_history = c.call_handler(
    report_schedule.list_runs, "definition", "schedule", "status", "limit"
)


def _schedule_pause(db: Database, a: Args) -> Result:
    return report_schedule.set_schedule_status(db, c.actor_from(a), a.code, "paused"), 0


def _schedule_resume(db: Database, a: Args) -> Result:
    return report_schedule.set_schedule_status(db, c.actor_from(a), a.code, "active", now=a.now), 0


def _register_reportsched(groups: SubParsers) -> None:
    g = c.add_group(groups, "reportsched", "scheduled report runs")
    c.register_table(
        g,
        {
            "add": (
                "schedule a report definition",
                _schedule_add,
                (
                    req("--code"),
                    req("--definition"),
                    req("--cadence"),
                    int_arg("--hour", 6),
                    ("--weekday", {"type": int}),
                    ("--day-of-month", {"type": int}),
                    dft("--format", "csv"),
                    dft("--recipients", ""),
                    "--now",
                ),
            ),
            "due": ("schedules due now (exit 1 when any)", _schedules_due, ("--at",)),
            "run-due": (
                "run due schedules into a directory (exit 1 on any failure)",
                _schedules_run_due,
                (req("--output-dir"), "--at"),
            ),
            "pause": ("pause a schedule", _schedule_pause, ("code",)),
            "resume": ("resume a schedule from now", _schedule_resume, ("code", "--now")),
        },
    )
    c.list_leaf(g, "list report schedules", _schedules_list, "--status")
    c.leaf(
        g,
        "history",
        "report run history",
        _schedule_history,
        "--definition",
        "--schedule",
        "--status",
        LIMIT,
    )


def register(groups: SubParsers) -> None:
    _register_reportdef(groups)
    _register_reportsched(groups)
