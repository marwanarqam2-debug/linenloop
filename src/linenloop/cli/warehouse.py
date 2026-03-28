"""Warehouse command group: export targets, jobs and runs.

Money crosses as integer cents (a ``cents`` target column),
ratios as basis points; source datasets and columns are the
report catalogue's allowlist, named exactly. Exit 1 is the
negative answer: a run that failed (its ledger row still
answers), a rendered failed run. Dates decisions depend on are
explicit flags; nothing reads the clock. The semantic layer,
data contracts and the overview live in
:mod:`linenloop.cli.warehouse_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import warehouse_jobs, warehouse_runs, warehouse_targets
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.warehouse_ops import register_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
tg, jb, rn = warehouse_targets, warehouse_jobs, warehouse_runs


def _column_add(db: Database, a: Args) -> Result:
    result = jb.add_job_column(
        db,
        c.actor_from(a),
        a.job,
        a.source,
        a.target,
        a.target_type,
        coercion=a.coercion,
        nullable=not a.not_null,
        default_value=a.default or "",
    )
    return result, 0


def _run_execute(db: Database, a: Args) -> Result:
    result = rn.execute_run(db, c.actor_from(a), a.code, a.job, a.on, max_rows=a.max_rows)
    result.pop("payload", None)
    return result, 0 if result["status"] == "succeeded" else 1


def _run_retry(db: Database, a: Args) -> Result:
    result = rn.retry_run(db, c.actor_from(a), a.code, a.failed, a.on, max_rows=a.max_rows)
    result.pop("payload", None)
    return result, 0 if result["status"] == "succeeded" else 1


def _run_show(db: Database, a: Args) -> Result:
    result = rn.get_run(db, a.code)
    result.pop("payload", None)
    return result, 0


def _run_render(db: Database, a: Args) -> Result:
    result = rn.render_run(db, a.code)
    return result, 0 if result["status"] == "succeeded" else 1


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "warehouse",
        "warehouse exports, BI semantic layer and data contracts",
    )
    c.register_table(
        group,
        {
            "target-add": (
                "register an export target (warehouse, lake, bi or file)",
                call(
                    tg.add_target,
                    "code",
                    "name",
                    "kind",
                    "destination",
                    "owner",
                    actor=True,
                    kw={"format": "format", "retention_days": "retention_days"},
                ),
                c.spec(
                    "code! name! kind! destination! owner!",
                    "format:default=csv retention-days:int=365",
                ),
            ),
            "target-list": (
                "export targets by status",
                call(tg.list_targets, "status", "limit"),
                c.spec("status @limit"),
            ),
            "target-status": (
                "pause, resume or retire an export target",
                call(tg.set_target_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "job-add": (
                "define an export job over a catalogue dataset",
                call(
                    jb.add_job,
                    "code",
                    "name",
                    "target",
                    "dataset",
                    "owner",
                    actor=True,
                    kw={
                        "load_mode": "load_mode",
                        "watermark_column": "watermark_column",
                        "max_retries": "max_retries",
                    },
                ),
                c.spec(
                    "code! name! target! dataset! owner!",
                    "load-mode:default=full watermark-column:default=",
                    "max-retries:int=3",
                ),
            ),
            "job-list": (
                "export jobs by status and dataset",
                call(jb.list_jobs, "status", "dataset", "limit"),
                c.spec("status dataset @limit"),
            ),
            "job-show": (
                "one export job with its column mappings",
                call(jb.job_detail, "code"),
                c.spec("=code"),
            ),
            "job-status": (
                "activate, pause, resume or retire an export job",
                call(jb.set_job_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "job-column-add": (
                "map one source column onto a target column (draft jobs)",
                _column_add,
                c.spec(
                    "job! source! target! target-type!",
                    "coercion:default=identity not-null:flag default:default=",
                ),
            ),
            "job-watermark-reset": (
                "rewind a paused job's watermark for a backfill",
                call(jb.reset_watermark, "code", actor=True, kw={"value": "value"}),
                c.spec("=code value:default="),
            ),
            "run-execute": (
                "execute an export job (exit 1 when the run fails)",
                _run_execute,
                c.spec("code! job! on! max-rows:int=10000"),
            ),
            "run-retry": (
                "retry a failed run as a new attempt (exit 1 on failure)",
                _run_retry,
                c.spec("code! failed! on! max-rows:int=10000"),
            ),
            "run-list": (
                "export runs by job and status",
                call(rn.list_runs, "job", "status", "limit"),
                c.spec("job status @limit"),
            ),
            "run-show": (
                "one export run's ledger facts",
                _run_show,
                c.spec("=code"),
            ),
            "run-render": (
                "the exact payload a run shipped, with its checksum",
                _run_render,
                c.spec("=code"),
            ),
        },
    )
    register_ops(group)
