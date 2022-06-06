"""Training: course validity, expiry computation, role requirements."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR, Cli
from linenloop import staff, training
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError


@pytest.fixture()
def seeded(db: Database) -> None:
    staff.add_staff(
        db,
        ACTOR,
        "DRV-1",
        "Dana",
        "driver",
        licence_class="C",
        licence_expires_on="2028-01-01",
        started_on="2026-01-01",
    )
    training.add_course(db, ACTOR, "SAFE-DRIVE", "Safe driving", 365, "driver")
    training.add_course(db, ACTOR, "INDUCT", "Induction", None, "driver,washer_operator")


def test_completion_computes_expiry_from_validity(db: Database, seeded: None) -> None:
    record = training.record_training(db, ACTOR, "DRV-1", "SAFE-DRIVE", "2027-01-10", "pat")
    assert record["expires_on"] == "2028-01-10"
    induction = training.record_training(db, ACTOR, "DRV-1", "INDUCT", "2027-01-10")
    assert induction["expires_on"] is None
    failed = training.record_training(db, ACTOR, "DRV-1", "SAFE-DRIVE", "2027-02-01", result="fail")
    assert failed["expires_on"] is None


def test_training_problems_missing_expired_and_current(db: Database, seeded: None) -> None:
    member = staff.get_staff(db, "DRV-1")
    problems = training.training_problems(db, member, "driver", date(2027, 1, 1))
    assert problems == ["missing required training INDUCT", "missing required training SAFE-DRIVE"]
    training.record_training(db, ACTOR, "DRV-1", "INDUCT", "2026-06-01")
    training.record_training(db, ACTOR, "DRV-1", "SAFE-DRIVE", "2026-06-01")
    assert training.training_problems(db, member, "driver", date(2027, 1, 1)) == []
    expired = training.training_problems(db, member, "driver", date(2027, 7, 1))
    assert expired == ["training SAFE-DRIVE expired on 2027-06-01"]
    # A later pass supersedes the expired one.
    training.record_training(db, ACTOR, "DRV-1", "SAFE-DRIVE", "2027-06-15")
    assert training.training_problems(db, member, "driver", date(2027, 7, 1)) == []


def test_course_validation_and_retirement(db: Database, seeded: None) -> None:
    with pytest.raises(ValidationError, match="required role"):
        training.add_course(db, ACTOR, "X-1", "X", 30, "pilot")
    with pytest.raises(ValidationError, match="repeat"):
        training.add_course(db, ACTOR, "X-1", "X", 30, "driver,driver")
    with pytest.raises(ValidationError, match="before the staff member started"):
        training.record_training(db, ACTOR, "DRV-1", "INDUCT", "2025-01-01")
    training.retire_course(db, ACTOR, "INDUCT")
    with pytest.raises(StateError, match="retired"):
        training.record_training(db, ACTOR, "DRV-1", "INDUCT", "2027-01-01")
    assert [c["code"] for c in training.required_courses(db, "driver")] == ["SAFE-DRIVE"]
    courses = {c["code"]: c for c in training.list_courses(db)}
    assert courses["SAFE-DRIVE"]["holders"] == 0


def test_compliance_matrix_summary_and_completion(db: Database, seeded: None) -> None:
    from linenloop import training_reports

    staff.add_staff(db, ACTOR, "WSH-1", "Wren", "washer_operator")
    training.record_training(db, ACTOR, "DRV-1", "INDUCT", "2026-06-01")
    training.record_training(db, ACTOR, "DRV-1", "SAFE-DRIVE", "2026-01-01")
    matrix = training_reports.compliance_matrix(db, "2027-02-01")
    states = {(r["staff_code"], r["course_code"]): r["state"] for r in matrix}
    assert states == {
        ("DRV-1", "INDUCT"): "current",
        ("DRV-1", "SAFE-DRIVE"): "expired",
        ("WSH-1", "INDUCT"): "missing",
    }
    summary = training_reports.compliance_summary(db, "2027-02-01")
    assert summary[0]["requirements"] == 3
    assert summary[0]["compliant_percent"] == 33.3
    completion = {r["course_code"]: r for r in training_reports.course_completion(db, "2027-02-01")}
    assert completion["INDUCT"]["completion_percent"] == 50.0
    assert completion["SAFE-DRIVE"]["current"] == 0
    expiring = training_reports.expiring_training(db, "2026-12-01", within_days=60)
    assert [(r["course_code"], r["days_left"]) for r in expiring] == [("SAFE-DRIVE", 31)]


def test_training_cli(cli: Cli) -> None:
    cli.ok("staff", "add", "--code", "WSH-1", "--name", "Wren", "--role", "washer_operator")
    cli.ok(
        "training",
        "course-add",
        "--code",
        "INDUCT",
        "--name",
        "Induction",
        "--roles",
        "washer_operator",
    )
    assert cli("training", "compliance", "--as-of", "2027-01-01") == 1
    cli.ok("training", "record", "--staff", "WSH-1", "--course", "INDUCT", "--on", "2026-12-01")
    cli.ok("training", "compliance", "--as-of", "2027-01-01")
    cli.ok("training", "courses")
    cli.ok("training", "records", "--staff", "WSH-1")
    cli.ok("training", "summary", "--as-of", "2027-01-01")
    cli.ok("training", "completion", "--as-of", "2027-01-01")


def test_record_lookup_and_filters(db: Database, seeded: None) -> None:
    from linenloop.errors import NotFoundError

    record = training.record_training(db, ACTOR, "DRV-1", "INDUCT", "2026-12-01")
    assert training.get_record(db, int(record["id"]))["course_code"] == "INDUCT"
    with pytest.raises(NotFoundError, match="training record"):
        training.get_record(db, 9999)
    assert len(training.list_records(db, staff_code="DRV-1")) == 1
    assert training.list_records(db, course_code="SAFE-DRIVE") == []
    assert [c["code"] for c in training.list_courses(db, status="active")] == [
        "INDUCT",
        "SAFE-DRIVE",
    ]
