"""Jobs: cron arithmetic, idempotency, overlap, retries, dead letters."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from conftest import ACTOR
from linenloop import job_handlers, job_runs, jobs
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.jobs_schedule import (
    next_occurrence,
    occurrences_between,
    parse_schedule,
)

NOW = "2027-01-04T08:00:00"  # a Monday


def make_job(db: Database, code: str = "nightly-health", **overrides: Any) -> Any:
    kwargs: dict[str, Any] = {
        "name": "Nightly health",
        "handler_kind": "health_snapshot",
        "schedule": "30 2 * * *",
        "now": NOW,
    }
    kwargs.update(overrides)
    return jobs.create_job(db, ACTOR, code, **kwargs)


@pytest.mark.parametrize(
    "expression, after, expected",
    [
        ("30 2 * * *", "2027-01-04T08:00", "2027-01-05T02:30"),
        ("30 2 * * *", "2027-01-04T02:30", "2027-01-05T02:30"),  # strictly after
        ("*/15 * * * *", "2027-01-04T08:07", "2027-01-04T08:15"),
        ("0 9 * * mon-fri", "2027-01-08T10:00", "2027-01-11T09:00"),  # Fri -> Mon
        ("0 0 29 2 *", "2027-03-01T00:00", "2028-02-29T00:00"),  # leap day
        ("0 0 1 jan *", "2027-06-15T00:00", "2028-01-01T00:00"),
        ("@daily", "2027-01-04T08:00", "2027-01-05T00:00"),
        ("@hourly", "2027-01-04T08:00", "2027-01-04T09:00"),
        ("0 0 * * 7", "2027-01-04T08:00", "2027-01-10T00:00"),  # 7 = Sunday
        # Both dom and dow restricted: standard cron OR semantics.
        ("0 0 15 * mon", "2027-01-04T08:00", "2027-01-11T00:00"),
        ("0 6-18/6 * * *", "2027-01-04T07:00", "2027-01-04T12:00"),
        ("0,30 9 * * *", "2027-01-04T09:00", "2027-01-04T09:30"),
    ],
)
def test_cron_next_occurrence(expression: str, after: str, expected: str) -> None:
    schedule = parse_schedule(expression)
    result = next_occurrence(schedule, datetime.fromisoformat(after))
    assert result == datetime.fromisoformat(expected)
    assert schedule.matches(result)


@pytest.mark.parametrize(
    "expression, message",
    [
        ("", "must not be blank"),
        ("* * * *", "five fields"),
        ("61 * * * *", "between 0 and 59"),
        ("* 24 * * *", "between 0 and 23"),
        ("*/0 * * * *", "positive number"),
        ("5/10 * * * *", "step needs"),
        ("10-5 * * * *", "reversed"),
        ("0 0 * * funday", "not a number"),
        ("@reboot", "unknown schedule alias"),
        ("0 0 L * *", "not a number"),
    ],
)
def test_cron_refusals(expression: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        parse_schedule(expression)


def test_cron_never_fires_refused_at_definition(db: Database) -> None:
    with pytest.raises(ValidationError, match="never fires"):
        make_job(db, schedule="0 0 31 2 *")


def test_occurrences_between_bounded() -> None:
    schedule = parse_schedule("0 9 * * *")
    found = occurrences_between(schedule, datetime(2027, 1, 1), datetime(2027, 1, 4, 9, 0))
    assert [moment.day for moment in found] == [1, 2, 3, 4]
    with pytest.raises(ValidationError, match="limit"):
        occurrences_between(schedule, datetime(2027, 1, 1), datetime(2027, 1, 2), 0)


def test_create_job_computes_next_run(db: Database) -> None:
    row = make_job(db)
    assert row["status"] == "active"
    assert row["next_run_at"] == "2027-01-05T02:30:00"
    assert row["overlap_policy"] == "skip"
    with pytest.raises(ValidationError, match="handler kind must be one of"):
        make_job(db, code="bad", handler_kind="shell")
    with pytest.raises(ValidationError, match="unknown key"):
        make_job(db, code="bad2", params={"command": "rm -rf /"})


def test_handler_param_validation() -> None:
    assert job_handlers.validate_handler_params("health_snapshot", {}) == {}
    with pytest.raises(ValidationError, match="unknown key"):
        job_handlers.validate_handler_params("health_snapshot", {"x": 1})
    with pytest.raises(ValidationError, match="must be non-blank"):
        job_handlers.validate_handler_params(
            "connector_import", {"connector": "c", "path": "f.csv"}
        )
    cleaned = job_handlers.validate_handler_params("diagnostics_bundle", {"recent_errors": 5})
    assert cleaned == {"recent_errors": 5}


def test_enqueue_due_idempotent_and_advances(db: Database) -> None:
    make_job(db)
    assert jobs.due_jobs(db, "2027-01-05T02:29:00") == []
    runs = jobs.enqueue_due(db, ACTOR, "2027-01-06T09:00:00")
    assert len(runs) == 1
    assert runs[0]["scheduled_for"] == "2027-01-05T02:30:00"
    assert runs[0]["idempotency_key"] == "nightly-health@2027-01-05T02:30:00"
    # Missed 2027-01-06 occurrence collapsed; next is after `at`.
    assert jobs.get_job(db, "nightly-health")["next_run_at"] == "2027-01-07T02:30:00"
    again = jobs.enqueue_due(db, ACTOR, "2027-01-06T09:00:00")
    assert again == []
    assert len(jobs.list_job_runs(db)) == 1


def test_manual_enqueue_idempotency_key(db: Database) -> None:
    make_job(db)
    first = jobs.enqueue_job(db, ACTOR, "nightly-health", "deploy-42", NOW)
    second = jobs.enqueue_job(db, ACTOR, "nightly-health", "deploy-42", NOW)
    assert first["id"] == second["id"]
    assert len(jobs.list_job_runs(db)) == 1


def test_execute_success_records_result(db: Database) -> None:
    make_job(db)
    run = jobs.enqueue_job(db, ACTOR, "nightly-health", "k1", NOW)
    finished = job_runs.execute_run(db, ACTOR, run["code"], "worker-1", NOW)
    assert finished["status"] == "succeeded"
    assert finished["attempt"] == 1
    assert '"schema_version"' in str(finished["result"])
    with pytest.raises(StateError, match="not claimable"):
        job_runs.execute_run(db, ACTOR, run["code"], "worker-1", NOW)


def failing_job(db: Database, max_attempts: int = 3) -> Any:
    # webhook_due with a fixed past moment succeeds; use a plugin
    # hook for a plugin that does not exist to force failure.
    return make_job(
        db,
        code="broken-hook",
        handler_kind="plugin_hook",
        params={"plugin": "ghost", "hook": "h", "record": {}},
        max_attempts=max_attempts,
        backoff_seconds=60,
    )


def test_retries_backoff_then_dead_letter(db: Database) -> None:
    failing_job(db)
    run = jobs.enqueue_job(db, ACTOR, "broken-hook", "k1", NOW)
    first = job_runs.execute_run(db, ACTOR, run["code"], "w", NOW)
    assert (first["status"], first["attempt"]) == ("failed", 1)
    assert first["available_at"] == "2027-01-04T08:01:00"  # +60s
    assert "no such plugin" in str(first["error"])
    # Not yet due: claiming early is refused.
    with pytest.raises(StateError, match="not claimable"):
        job_runs.execute_run(db, ACTOR, run["code"], "w", NOW)
    second = job_runs.execute_run(db, ACTOR, run["code"], "w", "2027-01-04T08:01:00")
    assert (second["status"], second["attempt"]) == ("failed", 2)
    assert second["available_at"] == "2027-01-04T08:03:00"  # +120s
    third = job_runs.execute_run(db, ACTOR, run["code"], "w", "2027-01-04T08:03:00")
    assert (third["status"], third["attempt"]) == ("dead", 3)
    dead = jobs.list_dead_letters(db)
    assert [r["code"] for r in dead] == [run["code"]]
    requeued = job_runs.requeue_run(db, ACTOR, run["code"], "2027-01-04T09:00:00")
    assert (requeued["status"], requeued["attempt"]) == ("queued", 0)


def test_overlap_skip_and_allow(db: Database) -> None:
    make_job(db)
    first = jobs.enqueue_job(db, ACTOR, "nightly-health", "k1", NOW)
    second = jobs.enqueue_job(db, ACTOR, "nightly-health", "k2", NOW)
    claimed = job_runs.claim_run(db, ACTOR, first["code"], "worker-1", NOW)
    assert claimed["status"] == "running"
    skipped = job_runs.execute_run(db, ACTOR, second["code"], "worker-2", NOW)
    assert skipped["status"] == "skipped_overlap"
    # After the lease expires the first run is claimable again.
    reclaimed = job_runs.claim_run(db, ACTOR, first["code"], "worker-2", "2027-01-04T08:06:00")
    assert reclaimed["locked_by"] == "worker-2"


def test_overlap_allow_runs_concurrently(db: Database) -> None:
    make_job(db, code="parallel", overlap_policy="allow")
    first = jobs.enqueue_job(db, ACTOR, "parallel", "k1", NOW)
    second = jobs.enqueue_job(db, ACTOR, "parallel", "k2", NOW)
    job_runs.claim_run(db, ACTOR, first["code"], "worker-1", NOW)
    claimed = job_runs.claim_run(db, ACTOR, second["code"], "worker-2", NOW)
    assert claimed["status"] == "running"


def test_pause_resume_recomputes_next_run(db: Database) -> None:
    make_job(db)
    jobs.set_job_status(db, ACTOR, "nightly-health", "paused", NOW)
    assert jobs.due_jobs(db, "2027-02-01T00:00:00") == []
    resumed = jobs.set_job_status(db, ACTOR, "nightly-health", "active", "2027-02-01T00:00:00")
    assert resumed["next_run_at"] == "2027-02-01T02:30:00"
    retired = jobs.set_job_status(db, ACTOR, "nightly-health", "retired", NOW)
    assert retired["next_run_at"] is None
    with pytest.raises(StateError, match="retired"):
        jobs.enqueue_job(db, ACTOR, "nightly-health", "k", NOW)


def test_run_due_jobs_sweep_isolates_failures(db: Database) -> None:
    make_job(db)
    failing_job(db, max_attempts=1)
    runs = job_runs.run_due_jobs(db, ACTOR, "2027-01-05T03:00:00")
    by_job = {run["job_code"]: run["status"] for run in runs}
    assert by_job == {"nightly-health": "succeeded", "broken-hook": "dead"}


def test_connector_import_handler(db: Database, tmp_path: Path) -> None:
    from linenloop import connectors

    connectors.create_connector(
        db,
        ACTOR,
        {
            "code": "hotels",
            "name": "Hotels",
            "target_entity": "customers",
            "source_format": "csv",
            "mapping": {"code": "Ref", "name": "Name", "kind": {"default": "hotel"}},
        },
    )
    (tmp_path / "hotels.csv").write_text("Ref,Name\nHTL-09,Seaside\n", encoding="utf-8")
    make_job(
        db,
        code="import-hotels",
        handler_kind="connector_import",
        params={"connector": "hotels", "path": "hotels.csv", "base": str(tmp_path)},
    )
    run = jobs.enqueue_job(db, ACTOR, "import-hotels", "k1", NOW)
    finished = job_runs.execute_run(db, ACTOR, run["code"], "w", NOW)
    assert finished["status"] == "succeeded"
    assert db.query_one("SELECT name FROM customers WHERE code = 'HTL-09'")["name"] == ("Seaside")


def test_each_handler_kind_runs(db: Database) -> None:
    health = job_handlers.run_handler(db, ACTOR, "health_snapshot", {}, NOW)
    assert health["checks_ok"] > 0
    bundle = job_handlers.run_handler(db, ACTOR, "diagnostics_bundle", {"recent_errors": 0}, NOW)
    assert bundle["bundle_code"] == "DIAG-0001"
    exported = job_handlers.run_handler(db, ACTOR, "config_export", {}, NOW)
    assert exported["export_code"] == "CFG-0001"
    outbox = job_handlers.run_handler(db, ACTOR, "outbox_summary", {}, NOW)
    assert outbox == {"by_status_channel": []}
    due = job_handlers.run_handler(db, ACTOR, "webhook_due", {}, NOW)
    assert due == {"due_deliveries": 0}
    catalogue = job_handlers.handler_catalogue()
    assert {entry["handler"] for entry in catalogue} == set(job_handlers.HANDLERS)


def test_handler_param_refusals() -> None:
    with pytest.raises(ValidationError, match="whole number"):
        job_handlers.validate_handler_params("diagnostics_bundle", {"recent_errors": True})
    with pytest.raises(ValidationError, match="params must be a JSON object"):
        job_handlers.validate_handler_params("health_snapshot", [])
    with pytest.raises(ValidationError, match="at most 500"):
        job_handlers.validate_handler_params(
            "connector_import",
            {"connector": "c", "path": "x" * 501, "base": "imports"},
        )
