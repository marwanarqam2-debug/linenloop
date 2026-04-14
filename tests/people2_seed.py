"""Seed shapes for the people II round.

Worker references are coded strings, so the seed needs no staff
records -- that self-containment is the point of the round.
Actors are named per role because several flows are second-person:
sam creates and runs, jo closes surveys and adopts optimisation
runs. The numbers are hand-checkable: apprentice APP-1 passes
milestones weighted 4000/6000 at 8000/9000 bps for a weighted
8600, survey responses score 8750 and 5000, pattern PAT-1 tiles
a team of four over its eight-day cycle with zero shortfall, and
the overtime pool water-fills to totals 450/450/600.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    people2_absence,
    people2_assessments,
    people2_cohorts,
    people2_mentors,
    people2_overtime,
    people2_patterns,
    people2_programmes,
    people2_survey_responses,
    people2_surveys,
    people2_wellbeing,
)
from linenloop.db import Database

SECOND = "jo"


def apprenticeship_world(db: Database) -> None:
    """Active programme, running cohort, mentor, two apprentices."""
    people2_programmes.add_programme(
        db,
        ACTOR,
        "PRG-1",
        "Laundry operative",
        "laundry",
        52,
        level=2,
        off_job_target_bps=2000,
        mentor_ratio_max=4,
        pass_mark_bps=5000,
    )
    people2_programmes.add_milestone(db, ACTOR, "MS-1", "PRG-1", "Wash hall basics", 1, 13, 4000)
    people2_programmes.add_milestone(
        db, ACTOR, "MS-2", "PRG-1", "Endpoint assessment", 2, 52, 6000, kind="endpoint"
    )
    people2_programmes.set_programme_status(db, ACTOR, "PRG-1", "active")
    people2_cohorts.add_cohort(
        db, ACTOR, "COH-1", "PRG-1", "2027 intake", "2027-01-04", "2028-01-03", 10
    )
    people2_cohorts.set_cohort_status(db, ACTOR, "COH-1", "recruiting")
    people2_mentors.add_mentor(
        db, ACTOR, "MEN-1", "SUP-1", "Sue Supervisor", "laundry", "2026-06-01", max_mentees=2
    )
    people2_cohorts.enrol_apprentice(
        db, ACTOR, "APP-1", "COH-1", "W-1", "2027-01-04", mentor_code="MEN-1"
    )
    people2_cohorts.enrol_apprentice(db, ACTOR, "APP-2", "COH-1", "W-2", "2027-01-04")
    people2_cohorts.set_cohort_status(db, ACTOR, "COH-1", "running")
    people2_cohorts.log_hours(db, ACTOR, "APP-1", 1200, 4800)
    people2_assessments.add_assessment(
        db, ACTOR, "ASM-1", "APP-1", "MS-1", "2027-04-01", "EXT-1", 8000
    )
    people2_assessments.add_assessment(
        db, ACTOR, "ASM-2", "APP-1", "MS-2", "2027-12-01", "EXT-1", 9000
    )
    people2_assessments.add_assessment(
        db, ACTOR, "ASM-3", "APP-2", "MS-1", "2027-04-01", "EXT-1", 4000
    )


def wellbeing_world(db: Database) -> None:
    """Active sleep programme, one initiative, closed survey, absence."""
    people2_wellbeing.add_wellbeing_programme(
        db,
        ACTOR,
        "WB-1",
        "Sleep well",
        "sleep",
        "2027-01-01",
        "2027-06-30",
        budget_cents=100000,
        target_participants=4,
    )
    people2_wellbeing.set_wellbeing_status(db, ACTOR, "WB-1", "active")
    people2_wellbeing.add_initiative(
        db, ACTOR, "INI-1", "WB-1", "Sleep workshop", "workshop", "2027-02-01", 10, cost_cents=20000
    )
    people2_wellbeing.record_participation(db, ACTOR, "INI-1", "W-1", minutes=60)
    people2_wellbeing.record_participation(db, ACTOR, "INI-1", "W-2", minutes=60)
    people2_wellbeing.record_participation(db, ACTOR, "INI-1", "W-3", attended=False)
    people2_surveys.add_survey(
        db,
        ACTOR,
        "SUR-1",
        "Energy survey",
        "2027-03-01",
        "2027-03-31",
        programme_code="WB-1",
        scale_max=5,
    )
    people2_surveys.add_question(db, ACTOR, "SUR-1", 1, "energy", "I feel rested")
    people2_surveys.add_question(
        db, ACTOR, "SUR-1", 2, "energy", "I feel exhausted", reverse_scored=True
    )
    people2_surveys.add_question(db, ACTOR, "SUR-1", 3, "sleep", "I sleep well", weight=2)
    people2_surveys.set_survey_status(db, ACTOR, "SUR-1", "open")
    people2_survey_responses.add_response(db, ACTOR, "SUR-1", "W-1", "2027-03-10", [5, 1, 4])
    people2_survey_responses.add_response(db, ACTOR, "SUR-1", "W-2", "2027-03-11", [3, 3, 3])
    people2_survey_responses.close_survey(db, SECOND, "SUR-1", "2027-04-01")
    snapshots = (
        ("ABS-1", "W-1", 2, 1),
        ("ABS-2", "W-2", 4, 2),
        ("ABS-3", "W-3", 10, 3),
        ("ABS-4", "W-4", 6, 2),
    )
    for code, worker, days, spells in snapshots:
        people2_absence.add_absence_snapshot(
            db,
            ACTOR,
            code,
            worker,
            "2027-01-01",
            "2027-06-30",
            100,
            absence_days=days,
            absence_spells=spells,
        )


def pattern_world(db: Database) -> None:
    """Two active patterns: rotating EEL LNNRR and earlies-only."""
    people2_patterns.add_pattern(
        db, ACTOR, "PAT-1", "Rotating eights", people2_patterns.parse_slots("E,E,L,L,N,N,R,R")
    )
    people2_patterns.set_pattern_status(db, ACTOR, "PAT-1", "active")
    people2_patterns.add_pattern(
        db, ACTOR, "PAT-2", "Earlies", people2_patterns.parse_slots("E,E,E,E,R,R,R")
    )
    people2_patterns.set_pattern_status(db, ACTOR, "PAT-2", "active")


def overtime_round(db: Database) -> None:
    """Draft round: pool 600, priors 0/300/600, one ineligible."""
    people2_overtime.add_overtime_round(
        db,
        ACTOR,
        "OT-1",
        "January overtime",
        "2027-01-01",
        "2027-01-31",
        600,
        [
            ("W-1", True, 600, 0, 1200),
            ("W-2", True, 600, 300, 1200),
            ("W-3", True, 300, 600, 1800),
            ("W-4", False, 600, 0, 1200),
        ],
    )
