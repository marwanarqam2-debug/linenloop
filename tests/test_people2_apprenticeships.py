"""Apprenticeships: programmes, cohorts, mentors, assessments."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import (
    people2_assessments,
    people2_cohorts,
    people2_mentors,
    people2_programmes,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from people2_seed import apprenticeship_world


def test_progress_exact(db: Database) -> None:
    apprenticeship_world(db)
    progress = people2_assessments.apprentice_progress(db, "APP-1")
    assert progress["passed_weight_bps"] == 10000
    assert progress["attempted_weight_bps"] == 10000
    assert progress["weighted_score_bps"] == 8600
    assert progress["grade_band"] == "merit"
    assert progress["off_job_ratio_bps"] == 2000
    assert progress["completion_eligible"] is True
    assert progress["expected_end_on"] == "2028-01-03"
    other = people2_assessments.apprentice_progress(db, "APP-2")
    assert other["passed_weight_bps"] == 0
    assert other["weighted_score_bps"] == 4000
    assert other["completion_eligible"] is False


def test_completion_guard_and_grade(db: Database) -> None:
    apprenticeship_world(db)
    with pytest.raises(ConflictError, match="not completion-eligible"):
        people2_assessments.set_apprentice_status(db, ACTOR, "APP-2", "completed", on="2027-12-15")
    done = people2_assessments.set_apprentice_status(
        db, ACTOR, "APP-1", "completed", on="2027-12-15"
    )
    assert done["status"] == "completed"
    assert done["grade"] == "merit"
    assert done["completed_on"] == "2027-12-15"
    report = people2_assessments.cohort_report(db, "COH-1")
    assert report["apprentices"] == 2
    assert report["completed"] == 1
    assert report["enrolled"] == 1
    assert report["mean_passed_weight_bps"] == 5000
    assert report["fill_bps"] == 1000


def test_programme_weights_gate_activation(db: Database) -> None:
    people2_programmes.add_programme(db, ACTOR, "P-X", "X", "laundry", 26)
    people2_programmes.add_milestone(db, ACTOR, "M-X", "P-X", "Only", 1, 26, 9000)
    with pytest.raises(ConflictError, match="9000 bps"):
        people2_programmes.set_programme_status(db, ACTOR, "P-X", "active")
    with pytest.raises(ConflictError, match="over 10000"):
        people2_programmes.add_milestone(db, ACTOR, "M-Y", "P-X", "More", 2, 26, 2000)
    with pytest.raises(ConflictError, match="sequence 1"):
        people2_programmes.add_milestone(db, ACTOR, "M-Z", "P-X", "Dup", 1, 26, 1000)


def test_mentor_rules(db: Database) -> None:
    apprenticeship_world(db)
    people2_mentors.add_mentor(db, ACTOR, "MEN-2", "DRV-1", "Dan Driver", "driving", "2026-01-01")
    with pytest.raises(ConflictError, match="does not match"):
        people2_cohorts.assign_mentor(db, ACTOR, "APP-2", "MEN-2")
    assigned = people2_cohorts.assign_mentor(db, ACTOR, "APP-2", "MEN-1")
    assert assigned["mentor_code"] == "MEN-1"
    # MEN-1 now carries two, its cap: a third apprentice is refused.
    people2_cohorts.enrol_apprentice(db, ACTOR, "APP-3", "COH-1", "W-3", "2027-01-04")
    with pytest.raises(ConflictError, match="cap is 2"):
        people2_cohorts.assign_mentor(db, ACTOR, "APP-3", "MEN-1")
    with pytest.raises(ConflictError, match="already mentor"):
        people2_mentors.add_mentor(
            db, ACTOR, "MEN-3", "SUP-1", "Sue Again", "laundry", "2026-01-01"
        )


def test_assessment_rules_and_resit(db: Database) -> None:
    apprenticeship_world(db)
    with pytest.raises(ConflictError, match="mentor cannot assess"):
        people2_assessments.add_assessment(
            db, ACTOR, "ASM-X", "APP-1", "MS-1", "2027-05-01", "SUP-1", 9000
        )
    resit = people2_assessments.add_assessment(
        db, ACTOR, "ASM-4", "APP-2", "MS-1", "2027-05-01", "EXT-1", 7000
    )
    assert resit["attempt_no"] == 2
    assert resit["outcome"] == "pass"
    progress = people2_assessments.apprentice_progress(db, "APP-2")
    assert progress["passed_weight_bps"] == 4000
    assert progress["weighted_score_bps"] == 7000
    # Voiding is second-person and restores the earlier attempt's view
    # only by removing the resit: latest recorded is the fail again.
    with pytest.raises(ConflictError, match="second person"):
        people2_assessments.void_assessment(db, ACTOR, "ASM-4")
    people2_assessments.void_assessment(db, "jo", "ASM-4")
    progress = people2_assessments.apprentice_progress(db, "APP-2")
    assert progress["passed_weight_bps"] == 0


def test_enrolment_and_input_failures(db: Database) -> None:
    apprenticeship_world(db)
    with pytest.raises(ConflictError, match="outside cohort"):
        people2_cohorts.enrol_apprentice(db, ACTOR, "APP-9", "COH-1", "W-9", "2026-12-01")
    with pytest.raises(NotFoundError):
        people2_cohorts.get_apprentice(db, "NOPE")
    with pytest.raises(ValidationError):
        people2_programmes.add_programme(db, ACTOR, "P-BAD", "Bad", "laundry", 52, level=9)
    with pytest.raises(ValidationError):
        people2_cohorts.log_hours(db, ACTOR, "APP-2", True, 60)  # type: ignore[arg-type]
