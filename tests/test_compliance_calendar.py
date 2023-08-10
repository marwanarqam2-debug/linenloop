"""Compliance calendar: obligations, generation, evidence, attestation."""

from __future__ import annotations

import hashlib

import pytest

from conftest import ACTOR, make_plant
from linenloop import compliance_calendar as cal
from linenloop import compliance_evidence as ev
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError

HASH = hashlib.sha256(b"evidence").hexdigest()


def add(db: Database, code: str = "OBL-1", **kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "title": "Quarterly discharge sampling",
        "category": "environmental",
        "frequency": "quarterly",
        "first_due_on": "2027-03-31",
    }
    args.update(kw)
    return cal.add_obligation(db, ACTOR, code, **args)  # type: ignore[arg-type]


def test_add_obligation(db: Database) -> None:
    make_plant(db)
    obligation = add(db, plant_code="NORTH", lead_days=21, source_reference="Permit schedule")
    assert obligation["status"] == "active"
    assert obligation["evidence_required"] == 1
    with pytest.raises(ValidationError, match="frequency must be one of"):
        add(db, "OBL-2", frequency="fortnightly")


def test_generate_occurrences_quarterly_idempotent(db: Database) -> None:
    add(db)
    result = cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-12-31")
    assert result["created"] == [
        "OBL-1-2027-03-31",
        "OBL-1-2027-06-30",
        "OBL-1-2027-09-30",
        "OBL-1-2027-12-31",
    ]
    again = cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-12-31")
    assert again["created_count"] == 0
    wider = cal.generate_occurrences(db, ACTOR, "OBL-1", "2028-03-31")
    assert wider["created"] == ["OBL-1-2028-03-31"]
    first = cal.get_occurrence(db, "OBL-1-2027-03-31")
    assert first["period_start_on"] == "2027-01-01"
    assert first["period_end_on"] == "2027-03-31"
    second = cal.get_occurrence(db, "OBL-1-2027-06-30")
    assert second["period_start_on"] == "2027-04-01"


def test_generate_month_end_clamping(db: Database) -> None:
    add(db, frequency="monthly", first_due_on="2027-01-31")
    result = cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-04-30")
    assert result["created"] == [
        "OBL-1-2027-01-31",
        "OBL-1-2027-02-28",
        "OBL-1-2027-03-31",
        "OBL-1-2027-04-30",
    ]


def test_generate_weekly_and_all(db: Database) -> None:
    add(db, "OBL-W", frequency="weekly", first_due_on="2027-01-04")
    add(db, "OBL-A", frequency="annual", first_due_on="2027-06-30")
    add(db, "OBL-P", frequency="monthly", first_due_on="2027-01-31")
    cal.set_obligation_status(db, ACTOR, "OBL-P", "paused")
    result = cal.generate_all(db, ACTOR, "2027-01-25")
    assert result["created_count"] == 4  # weekly x4, annual not yet due, paused skipped
    weekly = cal.list_occurrences(db, obligation_code="OBL-W")
    assert [o["due_on"] for o in weekly] == ["2027-01-04", "2027-01-11", "2027-01-18", "2027-01-25"]


def test_generate_retired_refused(db: Database) -> None:
    add(db)
    cal.set_obligation_status(db, ACTOR, "OBL-1", "retired")
    with pytest.raises(StateError, match="retired; occurrences are not generated"):
        cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-12-31")


def test_evidence_metadata_rules(db: Database) -> None:
    add(db)
    cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-03-31")
    with pytest.raises(ValidationError, match="64 lowercase hex"):
        ev.add_evidence(
            db, ACTOR, "EV-1", "OBL-1-2027-03-31", "report.pdf", "not-a-hash", 1024, "2027-03-30"
        )
    with pytest.raises(ConflictError, match="bare file name"):
        ev.add_evidence(
            db, ACTOR, "EV-1", "OBL-1-2027-03-31", "folder/report.pdf", HASH, 1024, "2027-03-30"
        )
    record = ev.add_evidence(
        db,
        ACTOR,
        "EV-1",
        "OBL-1-2027-03-31",
        "report.pdf",
        HASH.upper(),
        2048,
        "2027-03-30",
        media_type="application/pdf",
        storage_reference="vault://reports/1",
    )
    assert record["sha256"] == HASH  # normalised to lowercase
    assert record["recorded_by"] == ACTOR
    assert [e["code"] for e in ev.list_evidence(db, "OBL-1-2027-03-31")] == ["EV-1"]


def test_completion_enforces_evidence_and_attestation(db: Database) -> None:
    add(db)
    cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-06-30")
    with pytest.raises(ConflictError, match="requires evidence"):
        ev.complete_occurrence(db, ACTOR, "OBL-1-2027-03-31", "2027-03-31", "I attest")
    ev.add_evidence(db, ACTOR, "EV-1", "OBL-1-2027-03-31", "report.pdf", HASH, 10, "2027-03-30")
    with pytest.raises(ConflictError, match="requires an attestation"):
        ev.complete_occurrence(db, ACTOR, "OBL-1-2027-03-31", "2027-03-31")
    done = ev.complete_occurrence(
        db, ACTOR, "OBL-1-2027-03-31", "2027-04-02", "Sampling done and results filed"
    )
    assert done["status"] == "completed"
    assert done["attested_by"] == ACTOR
    assert done["evidence_records"] == 1
    with pytest.raises(StateError, match="cannot complete"):
        ev.complete_occurrence(db, ACTOR, "OBL-1-2027-03-31", "2027-04-03", "Again")


def test_completion_without_requirements(db: Database) -> None:
    add(db, evidence_required=False, attestation_required=False)
    cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-03-31")
    done = ev.complete_occurrence(db, ACTOR, "OBL-1-2027-03-31", "2027-03-31")
    assert done["status"] == "completed"
    assert done["attested_by"] == ""


def test_waive_occurrence(db: Database) -> None:
    add(db)
    cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-03-31")
    waived = ev.waive_occurrence(db, ACTOR, "OBL-1-2027-03-31", "Plant closed that quarter")
    assert waived["status"] == "waived"
    assert waived["waived_by"] == ACTOR
    with pytest.raises(StateError, match="evidence is not accepted"):
        ev.add_evidence(db, ACTOR, "EV-1", "OBL-1-2027-03-31", "r.pdf", HASH, 10, "2027-03-30")
    assert ev.overdue_report(db, "2027-06-01") == []


def test_overdue_and_upcoming(db: Database) -> None:
    add(db, lead_days=14)
    cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-12-31")
    rows = ev.overdue_report(db, "2027-07-15")
    assert [(r["code"], r["days_overdue"], r["escalation_level"]) for r in rows] == [
        ("OBL-1-2027-03-31", 106, 3),
        ("OBL-1-2027-06-30", 15, 2),
    ]
    upcoming = cal.upcoming(db, "2027-09-20")
    assert [r["code"] for r in upcoming] == [
        "OBL-1-2027-03-31",
        "OBL-1-2027-06-30",
        "OBL-1-2027-09-30",
    ]
    assert upcoming[-1]["days_until_due"] == 10
    assert upcoming[-1]["overdue"] is False


def test_completion_summary(db: Database) -> None:
    add(db)
    cal.generate_occurrences(db, ACTOR, "OBL-1", "2027-12-31")
    ev.add_evidence(db, ACTOR, "EV-1", "OBL-1-2027-03-31", "r.pdf", HASH, 10, "2027-03-30")
    ev.complete_occurrence(db, ACTOR, "OBL-1-2027-03-31", "2027-03-31", "Done")
    ev.add_evidence(db, ACTOR, "EV-2", "OBL-1-2027-06-30", "r2.pdf", HASH, 10, "2027-07-05")
    ev.complete_occurrence(db, ACTOR, "OBL-1-2027-06-30", "2027-07-05", "Done late")
    ev.waive_occurrence(db, ACTOR, "OBL-1-2027-09-30", "Not applicable")
    rows = ev.completion_summary(db, "2027-01-01", "2027-12-31")
    assert len(rows) == 1
    row = rows[0]
    assert (
        row["occurrences"],
        row["completed"],
        row["completed_late"],
        row["waived"],
        row["pending"],
    ) == (4, 2, 1, 1, 1)
    assert row["on_time_percent"] == 33.33
