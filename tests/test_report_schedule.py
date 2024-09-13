"""Report schedules: cadence arithmetic, due runs, failure recording."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

from conftest import ACTOR
from linenloop import report_builder as rb
from linenloop import report_schedule as rs
from linenloop import report_schedule_runs
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError

DEFINITION = {
    "group_by": ["kind"],
    "measures": [{"column": "id", "agg": "count", "alias": "n"}],
}


def _seed(db: Database) -> None:
    add_customer(db, ACTOR, "HTL-01", "Harbour", "hotel")
    rb.create_report_definition(db, ACTOR, "BY-KIND", "By kind", "customers", DEFINITION)


def test_next_run_daily_strictly_after() -> None:
    assert rs.next_run("daily", None, None, 6, datetime(2027, 1, 1, 5, 59)) == datetime(
        2027, 1, 1, 6
    )
    # Exactly on the hour schedules tomorrow, never itself again.
    assert rs.next_run("daily", None, None, 6, datetime(2027, 1, 1, 6, 0)) == datetime(
        2027, 1, 2, 6
    )
    assert rs.next_run("daily", None, None, 0, datetime(2027, 12, 31, 23, 0)) == datetime(
        2028, 1, 1, 0
    )


def test_next_run_weekly() -> None:
    # 2027-01-01 is a Friday; Monday is weekday 0.
    assert datetime(2027, 1, 1).weekday() == 4
    assert rs.next_run("weekly", 0, None, 7, datetime(2027, 1, 1, 9)) == datetime(2027, 1, 4, 7)
    # Same weekday before the hour stays today; after it, next week.
    assert rs.next_run("weekly", 4, None, 7, datetime(2027, 1, 1, 6)) == datetime(2027, 1, 1, 7)
    assert rs.next_run("weekly", 4, None, 7, datetime(2027, 1, 1, 7)) == datetime(2027, 1, 8, 7)


def test_next_run_monthly_clamps_without_sticking() -> None:
    assert rs.next_run("monthly", None, 31, 6, datetime(2027, 1, 15)) == datetime(2027, 1, 31, 6)
    # February clamps to the 28th (2027 is not a leap year)...
    assert rs.next_run("monthly", None, 31, 6, datetime(2027, 1, 31, 6)) == datetime(2027, 2, 28, 6)
    # ...and March returns to the 31st rather than sticking at 28.
    assert rs.next_run("monthly", None, 31, 6, datetime(2027, 2, 28, 6)) == datetime(2027, 3, 31, 6)
    assert rs.next_run("monthly", None, 29, 6, datetime(2028, 1, 30)) == datetime(2028, 2, 29, 6)


@pytest.mark.parametrize(
    "args",
    [
        ("daily", 1, None, 6),
        ("daily", None, 1, 6),
        ("weekly", None, None, 6),
        ("weekly", 7, None, 6),
        ("monthly", None, None, 6),
        ("monthly", None, 32, 6),
        ("hourly", None, None, 6),
        ("daily", None, None, 24),
    ],
)
def test_next_run_refuses_bad_cadence_shapes(
    args: tuple[str, int | None, int | None, int],
) -> None:
    with pytest.raises(ValidationError):
        rs.next_run(*args, datetime(2027, 1, 1))


def test_create_schedule_and_due(db: Database) -> None:
    _seed(db)
    schedule = rs.create_schedule(
        db,
        ACTOR,
        "S-DAILY",
        "BY-KIND",
        "daily",
        hour=6,
        recipients="ops@example.com, finance@example.com",
        now="2027-01-01T00:00:00",
    )
    assert schedule["next_run_at"] == "2027-01-01T06:00:00"
    assert schedule["last_run_at"] is None
    assert schedule["recipients"] == "ops@example.com,finance@example.com"
    assert schedule["definition_code"] == "BY-KIND"
    assert rs.due_schedules(db, "2027-01-01T05:59:00") == []
    due = rs.due_schedules(db, "2027-01-01T06:00:00")
    assert [row["code"] for row in due] == ["S-DAILY"]
    with pytest.raises(ValidationError, match="not a valid email"):
        rs.create_schedule(
            db,
            ACTOR,
            "S-BAD",
            "BY-KIND",
            "daily",
            recipients="not-an-email",
            now="2027-01-01T00:00:00",
        )


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_run_due_writes_file_and_advances(db: Database, tmp_path: Path) -> None:
    _seed(db)
    rs.create_schedule(db, ACTOR, "S-DAILY", "BY-KIND", "daily", hour=6, now="2027-01-01T00:00:00")
    results = report_schedule_runs.run_due(db, ACTOR, "2027-01-01T06:00:00", tmp_path)
    assert len(results) == 1
    run = results[0]
    assert run["status"] == "ok"
    assert run["rows"] == 1
    assert run["error"] == ""
    output = Path(str(run["output_path"]))
    assert output.name == "S-DAILY-20270101T060000.csv"
    assert output.read_text(encoding="utf-8") == "kind,n\nhotel,1\nTOTAL,1\n"
    schedule = rs.get_schedule(db, "S-DAILY")
    assert schedule["last_run_at"] == "2027-01-01T06:00:00"
    assert schedule["next_run_at"] == "2027-01-02T06:00:00"
    # Not due again at the same moment; history names the run.
    assert report_schedule_runs.run_due(db, ACTOR, "2027-01-01T06:00:00", tmp_path) == []
    history = report_schedule_runs.list_runs(db, definition_code="BY-KIND")
    assert [row["code"] for row in history] == [run["code"]]
    assert history[0]["schedule_code"] == "S-DAILY"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_run_due_records_failure_and_continues(db: Database, tmp_path: Path) -> None:
    _seed(db)
    rb.create_report_definition(db, ACTOR, "OTHER", "Other", "customers", DEFINITION)
    rs.create_schedule(db, ACTOR, "S-OK", "BY-KIND", "daily", hour=6, now="2027-01-01T00:00:00")
    rs.create_schedule(db, ACTOR, "S-BROKEN", "OTHER", "daily", hour=6, now="2027-01-01T00:00:00")
    # Retire OTHER behind the schedule's back: the state the retire
    # guard prevents, forced raw to prove run_due records, not raises.
    with db.write():
        db.execute("UPDATE report_definitions SET status = 'retired' WHERE code = 'OTHER'")
    results = report_schedule_runs.run_due(db, ACTOR, "2027-01-01T06:00:00", tmp_path)
    by_code = {row["schedule_code"]: row for row in results}
    assert by_code["S-OK"]["status"] == "ok"
    assert by_code["S-BROKEN"]["status"] == "failed"
    assert "retired" in str(by_code["S-BROKEN"]["error"])
    assert by_code["S-BROKEN"]["output_path"] == ""
    # Both schedules advanced; the broken one does not retry at once.
    assert rs.get_schedule(db, "S-BROKEN")["next_run_at"] == "2027-01-02T06:00:00"
    failed = report_schedule_runs.list_runs(db, status="failed")
    assert [row["schedule_code"] for row in failed] == ["S-BROKEN"]


def test_pause_and_resume_recomputes_next_run(db: Database) -> None:
    _seed(db)
    rs.create_schedule(
        db,
        ACTOR,
        "S-1",
        "BY-KIND",
        "weekly",
        weekday=0,
        hour=7,
        now="2027-01-01T00:00:00",
    )
    paused = rs.set_schedule_status(db, ACTOR, "S-1", "paused")
    assert paused["status"] == "paused"
    assert rs.due_schedules(db, "2027-02-01T00:00:00") == []
    with pytest.raises(StateError, match="already paused"):
        rs.set_schedule_status(db, ACTOR, "S-1", "paused")
    resumed = rs.set_schedule_status(db, ACTOR, "S-1", "active", now="2027-01-20T00:00:00")
    # Next Monday after 2027-01-20 (Wednesday) is 2027-01-25.
    assert resumed["next_run_at"] == "2027-01-25T07:00:00"
    assert [row["code"] for row in rs.list_schedules(db, status="active")] == ["S-1"]
