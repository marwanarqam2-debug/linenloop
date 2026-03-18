"""People II readiness digest.

Counts what a people manager asks each morning: apprentices in
training and how many are completion-eligible or past their
expected end date, mentors at cap, wellbeing programmes running
and surveys still open past their close date, shift patterns
active or carrying rule violations, optimisation runs completed
but not adopted (or infeasible), and overtime rounds allocated
but not closed. ``ready`` is false exactly when an apprentice is
past expected end still in training, a survey is open past its
close date, or an optimisation run found no feasible pattern --
states that mean the development system itself is behind.
Dates are explicit; nothing reads the clock.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.people2_assessments import apprentice_progress
from linenloop.people2_mentors import mentor_load
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def people2_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date")
    apprentices = db.query(
        "SELECT code FROM people2_apprentices"
        " WHERE status IN ('enrolled', 'on_break') ORDER BY code"
    )
    eligible = sum(
        1 for row in apprentices if apprentice_progress(db, str(row["code"]))["completion_eligible"]
    )
    overdue_apprentices = _count(
        db,
        "SELECT COUNT(*) AS n FROM people2_apprentices"
        " WHERE status IN ('enrolled', 'on_break') AND expected_end_on < ?",
        (day.isoformat(),),
    )
    mentors = db.query("SELECT id, max_mentees FROM people2_mentors WHERE status = 'active'")
    mentors_at_cap = sum(
        1 for mentor in mentors if mentor_load(db, int(mentor["id"])) >= int(mentor["max_mentees"])
    )
    surveys_overdue = _count(
        db,
        "SELECT COUNT(*) AS n FROM people2_surveys WHERE status = 'open' AND closes_on < ?",
        (day.isoformat(),),
    )
    infeasible_runs = _count(
        db,
        "SELECT COUNT(*) AS n FROM people2_optimisation_runs"
        " WHERE status = 'completed' AND feasible = 0",
    )
    return {
        "as_of": day.isoformat(),
        "active_programmes": _count(
            db, "SELECT COUNT(*) AS n FROM people2_programmes WHERE status = 'active'"
        ),
        "cohorts_running": _count(
            db, "SELECT COUNT(*) AS n FROM people2_cohorts WHERE status = 'running'"
        ),
        "apprentices_in_training": len(apprentices),
        "apprentices_completion_eligible": eligible,
        "apprentices_past_expected_end": overdue_apprentices,
        "active_mentors": len(mentors),
        "mentors_at_cap": mentors_at_cap,
        "wellbeing_programmes_active": _count(
            db, "SELECT COUNT(*) AS n FROM people2_wellbeing_programmes WHERE status = 'active'"
        ),
        "surveys_open": _count(
            db, "SELECT COUNT(*) AS n FROM people2_surveys WHERE status = 'open'"
        ),
        "surveys_open_past_close": surveys_overdue,
        "patterns_active": _count(
            db, "SELECT COUNT(*) AS n FROM people2_shift_patterns WHERE status = 'active'"
        ),
        "patterns_with_violations": _count(
            db,
            "SELECT COUNT(*) AS n FROM people2_shift_patterns"
            " WHERE status <> 'retired' AND violation_count > 0",
        ),
        "optimisation_runs_unadopted": _count(
            db, "SELECT COUNT(*) AS n FROM people2_optimisation_runs WHERE status = 'completed'"
        ),
        "optimisation_runs_infeasible": infeasible_runs,
        "overtime_rounds_allocated": _count(
            db, "SELECT COUNT(*) AS n FROM people2_overtime_rounds WHERE status = 'allocated'"
        ),
        "overtime_cost_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(total_cost_cents), 0) AS total"
            " FROM people2_overtime_rounds WHERE status IN ('allocated', 'closed')",
            (),
        ),
        "ready": overdue_apprentices == 0 and surveys_overdue == 0 and infeasible_runs == 0,
    }
