"""Pharma domain behaviour: grades, programmes, gowning, validation."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import (
    pharma_gowning,
    pharma_grades,
    pharma_programmes,
    pharma_quality,
    pharma_reports,
    pharma_validation,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, LinenloopError, ValidationError
from pharma_seed import QA, pharma_world, qualified_operator, released_batch


def test_grade_limits_and_duplicate_class(db: Database) -> None:
    pharma_world(db)
    grade = pharma_grades.get_grade(db, "GR-B")
    assert grade["particle_05_limit"] == 352000
    assert grade["status"] == "active"
    with pytest.raises(ValidationError, match="subset"):
        pharma_grades.add_grade(db, ACTOR, "GR-X", "Bad", "iso14644", "5", 100, 200, 1)
    with pytest.raises(ConflictError, match="already defines"):
        pharma_grades.add_grade(db, ACTOR, "GR-B2", "Again", "eu_gmp", "B", 100, 10, 1)
    with pytest.raises(LinenloopError):
        pharma_grades.add_grade(
            db,
            ACTOR,
            "GR-F",
            "Float",
            "iso14644",
            "6",
            100.5,
            10,
            1,  # type: ignore[arg-type]
        )
    headroom = pharma_grades.particle_headroom(grade, 176000, 2930)
    assert headroom["within_limits"] is True
    assert headroom["headroom_05_bps"] == 5000
    assert headroom["headroom_5_bps"] == 0
    # Retiring a grade with a live programme is refused.
    with pytest.raises(ConflictError, match="live programme"):
        pharma_grades.set_grade_status(db, ACTOR, "GR-B", "retired")


def test_programme_activation_gate_and_sets_required(db: Database) -> None:
    pharma_world(db)
    programme = pharma_programmes.get_programme(db, "PRG-B")
    assert programme["pieces_per_set"] == 4
    assert programme["sterile_required"] == 1
    pharma_programmes.add_programme(
        db,
        ACTOR,
        "PRG-C",
        "Grade C sets",
        "PHM-01",
        "NORTH",
        "GR-B",
        "per_shift",
        480,
        1,
        2000,
        "2027-01-01",
    )
    with pytest.raises(ConflictError, match="no garment lines"):
        pharma_programmes.set_programme_status(db, ACTOR, "PRG-C", "active")
    with pytest.raises(ConflictError, match="already carries"):
        pharma_programmes.add_garment(db, ACTOR, "PRG-B", "COV-01", "coverall", 1)
    # Per-entry: 10 operators x 5 shifts x 3 entries = 150 sets at 4500c.
    need = pharma_programmes.sets_required(programme, 10, 5, entries_per_shift=3)
    assert need["sets_required"] == 150
    assert need["total_cents"] == 675000
    with pytest.raises(ValidationError):
        pharma_programmes.add_programme(
            db,
            ACTOR,
            "PRG-D",
            "Bad price",
            "PHM-01",
            "NORTH",
            "GR-B",
            "daily",
            480,
            1,
            0,
            "2027-01-01",
        )


def test_gowning_streak_expiry_and_self_assessment(db: Database) -> None:
    pharma_world(db)
    pharma_gowning.add_qualification(db, ACTOR, "QUAL-1", "OP-01", "PRG-B")
    pharma_gowning.record_attempt(db, ACTOR, "QUAL-1", "2027-01-05", "pass", "ASR-01")
    pharma_gowning.record_attempt(db, ACTOR, "QUAL-1", "2027-01-06", "pass", "ASR-01")
    failed = pharma_gowning.record_attempt(db, ACTOR, "QUAL-1", "2027-01-07", "fail", "ASR-01")
    assert failed["consecutive_passes"] == 0
    assert failed["status"] == "pending"
    check = pharma_gowning.operator_qualified(db, "OP-01", "PRG-B", "2027-01-08")
    assert check["qualified"] is False
    assert "0 of 3" in str(check["reason"])
    for day in ("2027-01-08", "2027-01-09", "2027-01-10"):
        pharma_gowning.record_attempt(db, ACTOR, "QUAL-1", day, "pass", "ASR-01")
    row = pharma_gowning.get_qualification(db, "QUAL-1")
    assert row["status"] == "qualified"
    assert row["expires_on"] == "2028-01-10"
    assert row["attempt_count"] == 6
    assert (
        pharma_gowning.operator_qualified(db, "OP-01", "PRG-B", "2027-06-01")["qualified"] is True
    )
    expired = pharma_gowning.operator_qualified(db, "OP-01", "PRG-B", "2028-02-01")
    assert expired["qualified"] is False
    assert "expired" in str(expired["reason"])
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_gowning.record_attempt(db, ACTOR, "QUAL-1", "2027-02-01", "pass", "OP-01")
    unknown = pharma_gowning.operator_qualified(db, "OP-99", "PRG-B", "2027-06-01")
    assert unknown["qualified"] is False


def test_qualified_operator_seed_and_revoke(db: Database) -> None:
    pharma_world(db)
    qualified_operator(db)
    assert (
        pharma_gowning.operator_qualified(db, "OP-01", "PRG-B", "2027-03-01")["qualified"] is True
    )
    pharma_gowning.set_qualification_status(db, QA, "QUAL-1", "revoked")
    assert (
        pharma_gowning.operator_qualified(db, "OP-01", "PRG-B", "2027-03-01")["qualified"] is False
    )
    with pytest.raises(ConflictError, match="revoked"):
        pharma_gowning.record_attempt(db, ACTOR, "QUAL-1", "2027-03-02", "pass", "ASR-01")


def test_validation_protocol_lifecycle(db: Database) -> None:
    pharma_world(db)
    pharma_validation.add_protocol(
        db,
        ACTOR,
        "PQ-1",
        "Steriliser PQ",
        "pq",
        "NORTH",
        "IRR-01",
        programme_code="PRG-B",
    )
    with pytest.raises(ConflictError, match="no steps"):
        pharma_validation.set_protocol_status(db, QA, "PQ-1", "approved", "2027-01-10")
    pharma_validation.add_step(db, ACTOR, "PQ-1", 1, "Dose mapping", "250..400 deci-kGy")
    pharma_validation.add_step(db, ACTOR, "PQ-1", 2, "Bioburden", "<= 100 CFU")
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_validation.set_protocol_status(db, ACTOR, "PQ-1", "approved", "2027-01-10")
    pharma_validation.set_protocol_status(db, QA, "PQ-1", "approved", "2027-01-10")
    pharma_validation.set_protocol_status(db, ACTOR, "PQ-1", "executing")
    with pytest.raises(ConflictError, match="unexecuted"):
        pharma_validation.set_protocol_status(db, ACTOR, "PQ-1", "completed", "2027-01-12")
    pharma_validation.execute_step(db, ACTOR, "PQ-1", 1, "pass", "260..340 deci-kGy", "2027-01-11")
    pharma_validation.execute_step(db, ACTOR, "PQ-1", 2, "pass", "40 CFU", "2027-01-11")
    done = pharma_validation.set_protocol_status(db, ACTOR, "PQ-1", "completed", "2027-01-12")
    assert done["status"] == "completed"
    assert done["passed_steps"] == 2


def test_validation_failed_step_blocks_completion(db: Database) -> None:
    pharma_world(db)
    pharma_validation.add_protocol(db, ACTOR, "OQ-1", "Washer OQ", "oq", "NORTH", "WSH-01")
    pharma_validation.add_step(db, ACTOR, "OQ-1", 1, "Temperature", ">= 80C")
    pharma_validation.set_protocol_status(db, QA, "OQ-1", "approved", "2027-01-10")
    pharma_validation.set_protocol_status(db, ACTOR, "OQ-1", "executing")
    pharma_validation.execute_step(db, ACTOR, "OQ-1", 1, "fail", "72C", "2027-01-11")
    with pytest.raises(ConflictError, match="failed step"):
        pharma_validation.set_protocol_status(db, ACTOR, "OQ-1", "completed", "2027-01-12")
    failed = pharma_validation.set_protocol_status(db, ACTOR, "OQ-1", "failed")
    assert failed["failed_steps"] == 1


def test_deviation_and_capa_segregation(db: Database) -> None:
    pharma_world(db)
    pharma_quality.add_capa(db, ACTOR, "CAPA-1", "Retrain gowning", "OWN-01", "2027-03-01")
    pharma_quality.open_deviation(
        db, ACTOR, "DEV-1", "manual", "major", "Gowning breach observed", "2027-02-01"
    )
    with pytest.raises(ConflictError, match="without a linked capa"):
        pharma_quality.close_deviation(db, QA, "DEV-1", "2027-02-10")
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_quality.close_deviation(db, ACTOR, "DEV-1", "2027-02-10", capa_code="CAPA-1")
    closed = pharma_quality.close_deviation(db, QA, "DEV-1", "2027-02-10", capa_code="CAPA-1")
    assert closed["capa_code"] == "CAPA-1"
    pharma_quality.set_capa_status(db, ACTOR, "CAPA-1", "completed", "2027-02-20")
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_quality.set_capa_status(db, ACTOR, "CAPA-1", "verified", "2027-02-21")
    verified = pharma_quality.set_capa_status(db, QA, "CAPA-1", "verified", "2027-02-21")
    assert verified["status"] == "verified"


def test_billing_and_overview_reports(db: Database) -> None:
    pharma_world(db)
    released_batch(db, "BAT-1", quantity=100)
    released_batch(db, "BAT-2", quantity=50)
    report = pharma_reports.billing_report(db, "2027-02-01", "2027-02-28")
    assert report["batches"] == 2
    assert report["quantity_sets"] == 150
    assert report["total_cents"] == 150 * 4500
    lines = report["lines"]
    assert isinstance(lines, list) and lines[0]["programme_code"] == "PRG-B"
    empty = pharma_reports.billing_report(db, "2027-03-01", "2027-03-31")
    assert empty["total_cents"] == 0
    overview = pharma_reports.pharma_overview(db, "2027-02-10")
    assert overview["ready"] is True
    assert overview["active_programmes"] == 1
    assert overview["batches_by_status"] == {"released": 2}


def test_blank_actor_refused(db: Database) -> None:
    pharma_world(db)
    with pytest.raises(ValidationError, match="actor is required"):
        pharma_grades.add_grade(db, "  ", "GR-C", "Grade C", "eu_gmp", "C", 3520000, 29300, 100)
