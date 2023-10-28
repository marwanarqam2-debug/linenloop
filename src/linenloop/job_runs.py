"""Job run execution: claiming, overlap, retries, dead letters.

Split from :mod:`linenloop.jobs` (definitions and enqueueing).
Claim and finish are separate transactions with the handler in
between: a handler that imports a file or creates a bundle commits
its own work, and a process death mid-handler leaves a ``running``
run whose lease expiry makes it claimable again, attempt counted.
Failure is recorded state with exponential backoff until the run
dead-letters for a human; it is never an exception in the sweep.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, require_actor
from linenloop.errors import LinenloopError, StateError
from linenloop.job_handlers import run_handler
from linenloop.jobs import (
    _RUN_SELECT,
    MAX_BACKOFF_SECONDS,
    _moment,
    _stamp,
    enqueue_due,
    get_job,
    get_job_run,
)
from linenloop.platform_common import canonical_json


def _claimable(run: Row, moment: datetime) -> bool:
    if run["status"] in ("queued", "failed"):
        return str(run["available_at"]) <= _stamp(moment)
    if run["status"] == "running":
        # An expired lease means the claiming worker died; the run
        # is claimable again and the attempt will be counted.
        return bool(run["lock_expires_at"]) and str(run["lock_expires_at"]) <= _stamp(moment)
    return False


@mutation
def claim_run(
    db: Database,
    actor: str,
    run_code: str,
    worker: str,
    at: str | None = None,
    lease_seconds: int = 300,
) -> Row:
    """Claim a due run for a worker, enforcing overlap policy.

    With ``skip``, a sibling run holding an unexpired lock turns
    this run ``skipped_overlap`` (returned, not raised: skipping is
    the policy working, not an error). With ``allow`` the claim
    proceeds concurrently.
    """
    worker = v.require_text(worker, "worker", 100)
    v.require_int(lease_seconds, "lease seconds", 10, 86400)
    moment = _moment(at)
    run = get_job_run(db, run_code)
    if not _claimable(run, moment):
        raise StateError(
            f"job run {run_code} is {run['status']} and not claimable at {_stamp(moment)}"
        )
    job = get_job(db, str(run["job_code"]))
    if job["overlap_policy"] == "skip":
        sibling = db.query_one(
            "SELECT id FROM job_runs WHERE job_id = ? AND id != ?"
            " AND status = 'running' AND lock_expires_at > ?",
            (job["id"], run["id"], _stamp(moment)),
        )
        if sibling:
            db.execute(
                "UPDATE job_runs SET status = 'skipped_overlap', finished_at = ?,"
                " error = ? WHERE id = ?",
                (_stamp(moment), "a sibling run holds the lock", run["id"]),
            )
            db.audit(
                actor,
                "job.skipped_overlap",
                "job_run",
                int(run["id"]),
                {"job": job["code"], "run": run_code},
            )
            return get_job_run(db, run_code)
    db.execute(
        "UPDATE job_runs SET status = 'running', started_at = ?, locked_by = ?,"
        " lock_expires_at = ?, error = '' WHERE id = ?",
        (_stamp(moment), worker, _stamp(moment + timedelta(seconds=lease_seconds)), run["id"]),
    )
    db.audit(
        actor,
        "job.claim",
        "job_run",
        int(run["id"]),
        {"job": job["code"], "run": run_code, "worker": worker},
    )
    return get_job_run(db, run_code)


@mutation
def _finish_run(
    db: Database,
    actor: str,
    run: Row,
    moment: datetime,
    result: dict[str, Any] | None,
    error: str,
) -> Row:
    job = get_job(db, str(run["job_code"]))
    attempt = int(run["attempt"]) + 1
    if not error:
        status, available = "succeeded", str(run["available_at"])
    elif attempt >= int(job["max_attempts"]):
        status, available = "dead", str(run["available_at"])
    else:
        delay = min(
            MAX_BACKOFF_SECONDS,
            int(job["backoff_seconds"]) * (2 ** (attempt - 1)),
        )
        status = "failed"
        available = _stamp(moment + timedelta(seconds=delay))
    db.execute(
        "UPDATE job_runs SET status = ?, attempt = ?, available_at = ?,"
        " finished_at = ?, locked_by = '', lock_expires_at = NULL,"
        " result = ?, error = ? WHERE id = ?",
        (
            status,
            attempt,
            available,
            _stamp(moment),
            canonical_json(result or {}),
            error[:500],
            run["id"],
        ),
    )
    db.audit(
        actor,
        f"job.{status}",
        "job_run",
        int(run["id"]),
        {"job": job["code"], "run": run["code"], "attempt": attempt},
    )
    return get_job_run(db, str(run["code"]))


def execute_run(
    db: Database,
    actor: str,
    run_code: str,
    worker: str = "cli",
    at: str | None = None,
) -> Row:
    """Claim and execute one run; failure is recorded, not raised.

    Claim and finish are separate transactions with the handler in
    between: a handler that imports a file or creates a bundle
    commits its own work, and a process death mid-handler leaves a
    ``running`` run whose lease expiry makes it claimable again.
    """
    actor = require_actor(actor)
    moment = _moment(at)
    run = claim_run(db, actor, run_code, worker, _stamp(moment))
    if run["status"] == "skipped_overlap":
        return run
    job = get_job(db, str(run["job_code"]))
    try:
        result = run_handler(
            db,
            actor,
            str(job["handler_kind"]),
            json.loads(str(job["params"])),
            _stamp(moment),
        )
    except Exception as exc:  # handler failures are data for the retry loop
        message = (
            exc.message if isinstance(exc, LinenloopError) else (f"{type(exc).__name__}: {exc}")
        )
        return _finish_run(db, actor, run, moment, None, message)
    return _finish_run(db, actor, run, moment, result, "")


def run_due_jobs(
    db: Database,
    actor: str,
    at: str | None = None,
    worker: str = "cli",
    limit: int = 100,
) -> list[Row]:
    """Enqueue due jobs, then execute every claimable run.

    Each run succeeds, fails or dead-letters on its own; one broken
    handler neither blocks nor rolls back the others.
    """
    actor = require_actor(actor)
    v.require_int(limit, "limit", 1, 1000)
    moment = _moment(at)
    enqueue_due(db, actor, _stamp(moment))
    claimable = db.query(
        _RUN_SELECT + " WHERE (r.status IN ('queued', 'failed') AND r.available_at <= ?)"
        " OR (r.status = 'running' AND r.lock_expires_at <= ?)"
        " ORDER BY r.available_at, r.id LIMIT ?",
        (_stamp(moment), _stamp(moment), limit),
    )
    return [execute_run(db, actor, str(run["code"]), worker, _stamp(moment)) for run in claimable]


@mutation
def requeue_run(db: Database, actor: str, run_code: str, at: str | None = None) -> Row:
    """Return a dead/failed run to the queue with attempts reset."""
    run = get_job_run(db, run_code)
    if run["status"] not in ("dead", "failed"):
        raise StateError(f"job run {run_code} is {run['status']}; nothing to requeue")
    db.execute(
        "UPDATE job_runs SET status = 'queued', attempt = 0, available_at = ?,"
        " error = '', locked_by = '', lock_expires_at = NULL WHERE id = ?",
        (_stamp(_moment(at)), run["id"]),
    )
    db.audit(
        actor, "job.requeue", "job_run", int(run["id"]), {"job": run["job_code"], "run": run_code}
    )
    return get_job_run(db, run_code)
