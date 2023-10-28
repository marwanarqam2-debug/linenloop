"""Platform ops leaves: jobs, configuration as code, diagnostics.

Registered into the ``platform`` group by
:mod:`linenloop.cli.platform`. Exit-1 negatives: a job sweep with
failed or dead-lettered runs, a config plan containing conflicts,
and a diagnostics bundle whose health is not ``ok`` (the bundle is
still produced and recorded -- exit 1 reports the finding, it does
not withhold the evidence).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    config_apply,
    config_as_code,
    diagnostics,
    job_handlers,
    job_runs,
    jobs,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.jobs_schedule import describe_schedule, next_occurrence, parse_schedule
from linenloop.validation import parse_moment

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG
BASE = dft("--base", ".")


def _job_create(db: Database, a: Args) -> Result:
    row = jobs.create_job(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.handler_kind,
        a.schedule,
        params=c.json_object(a.params, "params") if a.params else {},
        max_attempts=a.max_attempts,
        backoff_seconds=a.backoff_seconds,
        overlap_policy=a.overlap,
        now=a.now,
    )
    return row, 0


def _job_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return jobs.set_job_status(db, c.actor_from(a), a.code, status, a.now), 0

    return handle


def _job_run_due(db: Database, a: Args) -> Result:
    runs = job_runs.run_due_jobs(db, c.actor_from(a), a.at, a.worker, a.limit)
    failed = [run for run in runs if run["status"] in ("failed", "dead")]
    return runs, 1 if failed else 0


def _job_preview(db: Database, a: Args) -> Result:
    schedule = parse_schedule(a.schedule)
    after = parse_moment(a.after, "after") if a.after else None
    result = describe_schedule(a.schedule)
    if after is not None:
        result["next_after"] = next_occurrence(schedule, after).isoformat(timespec="seconds")
    return result, 0


def _config_export(db: Database, a: Args) -> Result:
    if a.out:
        result = config_apply.write_config_export_file(
            db, c.actor_from(a), a.out, a.base, a.tenant, a.force
        )
        return result, 0
    return config_as_code.export_config(db, c.actor_from(a), a.tenant), 0


def _config_plan(db: Database, a: Args) -> Result:
    if a.document and a.file:
        raise ValidationError("pass --document or --file, not both")
    if a.file:
        plan = config_as_code.plan_config_file(db, c.actor_from(a), a.file, a.base)
    elif a.document:
        plan = config_as_code.plan_config(
            db, c.actor_from(a), c.json_object(a.document, "document")
        )
    else:
        raise ValidationError("pass --document JSON or --file PATH")
    return plan, 1 if plan["summary"]["conflict"] else 0


def _diagnostics_bundle(db: Database, a: Args) -> Result:
    if a.out:
        result = diagnostics.write_bundle_file(
            db, c.actor_from(a), a.out, a.base, a.recent_errors, a.force
        )
        return result, 0 if result["health_status"] == "ok" else 1
    bundle = diagnostics.create_bundle(db, c.actor_from(a), a.recent_errors)
    return bundle, 0 if bundle["health"]["status"] == "ok" else 1


def _register_jobs(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "job-create": (
                "define a scheduled job",
                _job_create,
                (
                    req("--code"),
                    req("--name"),
                    req("--handler-kind"),
                    req("--schedule"),
                    "--params",
                    int_arg("--max-attempts", 3),
                    int_arg("--backoff-seconds", 60),
                    dft("--overlap", "skip"),
                    "--now",
                ),
            ),
            "job-list": (
                "list jobs",
                lambda db, a: (jobs.list_jobs(db, a.status, a.limit), 0),
                ("--status", LIMIT),
            ),
            "job-show": (
                "show one job",
                lambda db, a: (jobs.get_job(db, a.code), 0),
                ("code",),
            ),
            "job-handlers": (
                "the closed handler catalogue",
                lambda db, a: (job_handlers.handler_catalogue(), 0),
                (),
            ),
            "job-preview": (
                "parse a schedule and preview its next occurrence",
                _job_preview,
                (req("--schedule"), "--after"),
            ),
            "job-due": (
                "jobs due at a moment (exit 1 when any)",
                lambda db, a: c.negative(jobs.due_jobs(db, a.at)),
                ("--at",),
            ),
            "job-enqueue": (
                "enqueue one run under an idempotency key",
                lambda db, a: (jobs.enqueue_job(db, c.actor_from(a), a.code, a.key, a.at), 0),
                ("code", req("--key"), "--at"),
            ),
            "job-enqueue-due": (
                "enqueue runs for every due job",
                lambda db, a: (jobs.enqueue_due(db, c.actor_from(a), a.at), 0),
                ("--at",),
            ),
            "job-run-due": (
                "enqueue and execute due runs (exit 1 on failure)",
                _job_run_due,
                ("--at", dft("--worker", "cli"), int_arg("--limit", 100)),
            ),
            "job-execute": (
                "claim and execute one run",
                lambda db, a: (
                    job_runs.execute_run(db, c.actor_from(a), a.code, a.worker, a.at),
                    0,
                ),
                ("code", dft("--worker", "cli"), "--at"),
            ),
            "job-runs": (
                "job run history",
                lambda db, a: (jobs.list_job_runs(db, a.job, a.status, a.limit), 0),
                ("--job", "--status", LIMIT),
            ),
            "job-dead": (
                "dead-lettered runs (exit 1 when any)",
                lambda db, a: c.negative(jobs.list_dead_letters(db, a.limit)),
                (LIMIT,),
            ),
            "job-requeue": (
                "return a dead/failed run to the queue",
                lambda db, a: (job_runs.requeue_run(db, c.actor_from(a), a.code, a.at), 0),
                ("code", "--at"),
            ),
        },
    )
    for verb, status in (
        ("job-pause", "paused"),
        ("job-resume", "active"),
        ("job-retire", "retired"),
    ):
        c.leaf(group, verb, f"mark a job {status}", _job_status(status), "code", "--now")


def _register_config(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "config-export": (
                "export configuration as a versioned document",
                _config_export,
                ("--tenant", "--out", BASE, c.flag("--force")),
            ),
            "config-plan": (
                "diff a config document (exit 1 on conflicts)",
                _config_plan,
                ("--document", "--file", BASE),
            ),
            "config-apply": (
                "apply a planned change set",
                lambda db, a: (config_apply.apply_config(db, c.actor_from(a), a.code), 0),
                ("code",),
            ),
            "config-plans": (
                "list config change sets",
                lambda db, a: (config_as_code.list_change_sets(db, a.status, a.limit), 0),
                ("--status", LIMIT),
            ),
            "config-show": (
                "show one change set with its items",
                lambda db, a: (config_as_code.get_change_set(db, a.code), 0),
                ("code",),
            ),
        },
    )


def _register_diagnostics(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "diagnostics-bundle": (
                "create a redacted diagnostics bundle",
                _diagnostics_bundle,
                (int_arg("--recent-errors", 20), "--out", BASE, c.flag("--force")),
            ),
            "diagnostics-list": (
                "list diagnostics bundles",
                lambda db, a: (diagnostics.list_bundles(db, a.limit), 0),
                (LIMIT,),
            ),
            "diagnostics-show": (
                "show one stored bundle",
                lambda db, a: (diagnostics.get_bundle(db, a.code), 0),
                ("code",),
            ),
        },
    )


def register_ops(group: SubParsers) -> None:
    _register_jobs(group)
    _register_config(group)
    _register_diagnostics(group)
