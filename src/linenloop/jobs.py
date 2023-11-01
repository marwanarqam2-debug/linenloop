"""Scheduled jobs engine: definitions, runs, retries, dead letters.

Jobs are declared handlers (see :mod:`linenloop.job_handlers`) on
cron-like schedules (see :mod:`linenloop.jobs_schedule`). The
engine's contract, in the order operators ask about it:

* **Idempotency** -- every run carries a unique idempotency key.
  Scheduled runs derive it from job + scheduled moment, so
  re-running the enqueue sweep (or two schedulers racing) creates
  one run, never two. Manual enqueue takes the caller's key and
  returns the existing run for a repeat.
* **Overlap prevention** -- a job with ``overlap_policy=skip``
  (the default) never runs concurrently with itself: a run claimed
  while a sibling holds an unexpired lock is recorded
  ``skipped_overlap`` instead of piling up behind it.
* **Retries** -- a failed run retries with exponential backoff
  (``backoff_seconds * 2**(attempt-1)``, capped at a day) until
  ``max_attempts``, then parks as ``dead`` for a human, who can
  requeue it. Failure is recorded state, not an exception.
* **Missed occurrences** are not caught up, matching report
  schedules: after downtime a job runs once for its latest due
  occurrence, not once per missed slot.
* **Locks expire**: a run claimed by a worker that died becomes
  claimable again after its lease, with the attempt counted.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError
from linenloop.job_handlers import validate_handler_params
from linenloop.jobs_schedule import next_occurrence, parse_schedule
from linenloop.platform_common import canonical_json
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded

JOB_STATUSES = ("active", "paused", "retired")
RUN_STATUSES = (
    "queued",
    "running",
    "succeeded",
    "failed",
    "dead",
    "skipped_overlap",
)
OVERLAP_POLICIES = ("skip", "allow")
MAX_BACKOFF_SECONDS = 86400
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
_RUN_SELECT = (
    "SELECT r.*, j.code AS job_code, j.handler_kind FROM job_runs r JOIN jobs j ON j.id = r.job_id"
)


def _moment(value: str | None, field: str = "at") -> datetime:
    if value:
        return v.naive_utc(v.parse_moment(value, field))
    return datetime.fromisoformat(utc_now())


def _stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


@mutation
def create_job(
    db: Database,
    actor: str,
    code: str,
    name: str,
    handler_kind: str,
    schedule: str,
    params: dict[str, Any] | None = None,
    max_attempts: int = 3,
    backoff_seconds: int = 60,
    overlap_policy: str = "skip",
    now: str | None = None,
) -> Row:
    """Define a job; the schedule must fire within four years."""
    code = v.require_code(code, "job code")
    cleaned_params = validate_handler_params(handler_kind, params or {})
    parsed = parse_schedule(schedule)
    v.require_int(max_attempts, "max attempts", 1, 10)
    v.require_int(backoff_seconds, "backoff seconds", 1, MAX_BACKOFF_SECONDS)
    overlap_policy = v.require_choice(overlap_policy, OVERLAP_POLICIES, "overlap policy")
    ensure_new_code(db, "jobs", code, "job")
    moment = _moment(now, "now")
    upcoming = next_occurrence(parsed, moment)
    stamp = utc_now()
    cursor = db.execute(
        "INSERT INTO jobs (code, name, handler_kind, params, schedule, status,"
        " max_attempts, backoff_seconds, overlap_policy, next_run_at,"
        " created_by, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            handler_kind,
            canonical_json(cleaned_params),
            parsed.expression,
            max_attempts,
            backoff_seconds,
            overlap_policy,
            _stamp(upcoming),
            actor,
            stamp,
            stamp,
        ),
    )
    db.audit(
        actor,
        "job.create",
        "job",
        int(cursor.lastrowid or 0),
        {"code": code, "handler": handler_kind, "schedule": parsed.expression},
    )
    return get_job(db, code)


def get_job(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM jobs WHERE code = ?", code, "job", "job code")


def list_jobs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, JOB_STATUSES)
    return list_coded(db, "jobs", limit, ("status", status))


@mutation
def set_job_status(db: Database, actor: str, code: str, status: str, now: str | None = None) -> Row:
    """Pause, resume or retire. Resuming recomputes the next run.

    Keeping a stale ``next_run_at`` across a pause would fire the
    job the moment it resumes, however long it was paused for --
    the same reasoning as report schedules.
    """
    status = v.require_choice(status, JOB_STATUSES, "job status")
    job = get_job(db, code)
    check_transition(str(job["status"]), status, _TRANSITIONS, "job", code)
    upcoming = job["next_run_at"]
    if status == "active":
        upcoming = _stamp(
            next_occurrence(parse_schedule(str(job["schedule"])), _moment(now, "now"))
        )
    if status == "retired":
        upcoming = None
    db.execute(
        "UPDATE jobs SET status = ?, next_run_at = ?, updated_at = ? WHERE id = ?",
        (status, upcoming, utc_now(), job["id"]),
    )
    db.audit(
        actor,
        "job.status",
        "job",
        int(job["id"]),
        {"code": code, "from": job["status"], "to": status},
    )
    return get_job(db, code)


def due_jobs(db: Database, at: str | None = None) -> list[Row]:
    """Active jobs whose next scheduled occurrence is due by ``at``."""
    moment = _stamp(_moment(at))
    return db.query(
        "SELECT * FROM jobs WHERE status = 'active' AND next_run_at <= ?"
        " ORDER BY next_run_at, code",
        (moment,),
    )


def _run_code(db: Database, job: Row, scheduled_for: str) -> str:
    base = f"{job['code']}-{scheduled_for.replace('-', '').replace(':', '')}"
    base = base.replace("T", "-")[:64]
    candidate, suffix = base, 2
    while db.query_one("SELECT id FROM job_runs WHERE code = ?", (candidate,)):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _enqueue(db: Database, actor: str, job: Row, scheduled_for: str, key: str) -> Row:
    existing = db.query_one(_RUN_SELECT + " WHERE r.idempotency_key = ?", (key,))
    if existing:
        return existing
    cursor = db.execute(
        "INSERT INTO job_runs (code, job_id, scheduled_for, idempotency_key,"
        " status, attempt, available_at, actor, created_at)"
        " VALUES (?, ?, ?, ?, 'queued', 0, ?, ?, ?)",
        (
            _run_code(db, job, scheduled_for),
            job["id"],
            scheduled_for,
            key,
            scheduled_for,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "job.enqueue",
        "job_run",
        int(cursor.lastrowid or 0),
        {"job": job["code"], "scheduled_for": scheduled_for, "key": key},
    )
    return get_job_run_by_id(db, int(cursor.lastrowid or 0))


@mutation
def enqueue_job(
    db: Database,
    actor: str,
    code: str,
    idempotency_key: str,
    at: str | None = None,
) -> Row:
    """Manually enqueue one run; a repeated key returns the same run."""
    key = v.require_text(idempotency_key, "idempotency key", 200)
    job = get_job(db, code)
    if job["status"] == "retired":
        raise StateError(f"job {code} is retired; it cannot be enqueued")
    return _enqueue(db, actor, job, _stamp(_moment(at)), key)


@mutation
def enqueue_due(db: Database, actor: str, at: str | None = None) -> list[Row]:
    """Enqueue one run per due job and advance each schedule.

    The scheduled-for moment is the job's stored ``next_run_at``
    (the occurrence that came due), and the schedule then advances
    past ``at`` in one step: missed occurrences collapse into the
    single run, they do not queue up behind it.
    """
    moment = _moment(at)
    runs: list[Row] = []
    for job in due_jobs(db, _stamp(moment)):
        scheduled_for = str(job["next_run_at"])
        key = f"{job['code']}@{scheduled_for}"
        runs.append(_enqueue(db, actor, job, scheduled_for, key))
        upcoming = next_occurrence(parse_schedule(str(job["schedule"])), moment)
        db.execute(
            "UPDATE jobs SET next_run_at = ?, last_run_at = ?, updated_at = ? WHERE id = ?",
            (_stamp(upcoming), scheduled_for, utc_now(), job["id"]),
        )
    return runs


def get_job_run(db: Database, code: str) -> Row:
    return fetch_by_code(db, _RUN_SELECT + " WHERE r.code = ?", code, "job run", "run code")


def get_job_run_by_id(db: Database, run_id: int) -> Row:
    v.require_int(run_id, "run id", minimum=1)
    row = db.query_one(_RUN_SELECT + " WHERE r.id = ?", (run_id,))
    if row is None:
        raise NotFoundError(f"no such job run: {run_id}")
    return row


def list_job_runs(
    db: Database,
    job_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RUN_STATUSES)
    if job_code is not None:
        get_job(db, job_code)
    return db.query(
        _RUN_SELECT + " WHERE (? IS NULL OR j.code = ?) AND (? IS NULL OR r.status = ?)"
        " ORDER BY r.id DESC LIMIT ?",
        (job_code, job_code, status, status, limit),
    )


def list_dead_letters(db: Database, limit: int = 500) -> list[Row]:
    """Runs that exhausted their attempts and wait for a human."""
    return list_job_runs(db, status="dead", limit=limit)
