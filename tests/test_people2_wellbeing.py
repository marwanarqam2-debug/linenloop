"""Wellbeing: initiatives, participation, surveys, absence linkage."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import (
    people2_absence,
    people2_survey_responses,
    people2_surveys,
    people2_wellbeing,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from people2_seed import SECOND, wellbeing_world


def test_summary_exact(db: Database) -> None:
    wellbeing_world(db)
    summary = people2_wellbeing.wellbeing_summary(db, "WB-1")
    assert summary["initiatives"] == 1
    assert summary["participants"] == 2
    assert summary["attendances"] == 2
    assert summary["participation_minutes"] == 120
    assert summary["spend_cents"] == 20000
    assert summary["budget_used_bps"] == 2000
    assert summary["target_reached_bps"] == 5000
    assert summary["cost_per_participant_cents"] == 10000


def test_survey_scoring_exact(db: Database) -> None:
    wellbeing_world(db)
    detail = people2_survey_responses.survey_detail(db, "SUR-1")
    assert detail["status"] == "closed"
    assert detail["respondent_count"] == 2
    assert detail["mean_bps"] == 6875
    dimensions = {row["dimension"]: row for row in detail["dimensions"]}
    assert dimensions["energy"]["mean_bps"] == 7500
    assert dimensions["energy"]["answer_count"] == 4
    assert dimensions["sleep"]["mean_bps"] == 6250
    assert dimensions["sleep"]["answer_count"] == 2


def test_absence_linkage_exact(db: Database) -> None:
    wellbeing_world(db)
    report = people2_absence.absence_linkage(db, "WB-1", "2027-01-01", "2027-06-30")
    assert report["sufficient"] is True
    assert report["participants"]["workers"] == 2
    assert report["participants"]["absence_rate_bps"] == 300
    assert report["participants"]["spells_per_worker_milli"] == 1500
    assert report["non_participants"]["absence_rate_bps"] == 800
    assert report["absence_rate_difference_bps"] == 500
    assert report["relative_reduction_bps"] == 6250
    empty = people2_absence.absence_linkage(db, "WB-1", "2028-01-01", "2028-06-30")
    assert empty["sufficient"] is False


def test_budget_capacity_and_duplicates(db: Database) -> None:
    wellbeing_world(db)
    with pytest.raises(ConflictError, match="over its budget"):
        people2_wellbeing.add_initiative(
            db, ACTOR, "INI-2", "WB-1", "Big", "campaign", "2027-03-01", 10, cost_cents=90000
        )
    with pytest.raises(ConflictError, match="outside programme"):
        people2_wellbeing.add_initiative(
            db, ACTOR, "INI-3", "WB-1", "Late", "class", "2027-09-01", 10
        )
    with pytest.raises(ConflictError, match="already recorded"):
        people2_wellbeing.record_participation(db, ACTOR, "INI-1", "W-1")
    with pytest.raises(ConflictError, match="no minutes"):
        people2_wellbeing.record_participation(
            db, ACTOR, "INI-1", "W-9", attended=False, minutes=30
        )


def test_survey_rules(db: Database) -> None:
    people2_wellbeing.add_wellbeing_programme(
        db, ACTOR, "WB-X", "X", "general", "2027-01-01", "2027-12-31"
    )
    people2_surveys.add_survey(
        db, ACTOR, "SUR-X", "X survey", "2027-02-01", "2027-02-28", programme_code="WB-X"
    )
    with pytest.raises(ConflictError, match="no questions"):
        people2_surveys.set_survey_status(db, ACTOR, "SUR-X", "open")
    people2_surveys.add_question(db, ACTOR, "SUR-X", 1, "energy", "Rested?")
    people2_surveys.set_survey_status(db, ACTOR, "SUR-X", "open")
    with pytest.raises(ValidationError, match="1 questions; 2 answers"):
        people2_survey_responses.add_response(db, ACTOR, "SUR-X", "W-1", "2027-02-10", [3, 3])
    with pytest.raises(ValidationError):
        people2_survey_responses.add_response(db, ACTOR, "SUR-X", "W-1", "2027-02-10", [9])
    people2_survey_responses.add_response(db, ACTOR, "SUR-X", "W-1", "2027-02-10", [5])
    with pytest.raises(ConflictError, match="already responded"):
        people2_survey_responses.add_response(db, ACTOR, "SUR-X", "W-1", "2027-02-11", [4])
    with pytest.raises(ConflictError, match="second person"):
        people2_survey_responses.close_survey(db, ACTOR, "SUR-X", "2027-03-01")
    closed = people2_survey_responses.close_survey(db, SECOND, "SUR-X", "2027-03-01")
    assert closed["mean_bps"] == 10000


def test_absence_snapshot_rules(db: Database) -> None:
    with pytest.raises(ConflictError, match="spells with no absence"):
        people2_absence.add_absence_snapshot(
            db,
            ACTOR,
            "A-1",
            "W-1",
            "2027-01-01",
            "2027-01-31",
            20,
            absence_days=0,
            absence_spells=1,
        )
    with pytest.raises(ValidationError):
        people2_absence.add_absence_snapshot(
            db, ACTOR, "A-2", "W-1", "2027-01-01", "2027-01-31", 20, absence_days=21
        )
