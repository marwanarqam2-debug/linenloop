"""Doctor checks for the people II round.

Failures are broken invariants the domain enforces on write --
active programmes whose milestone weights do not sum to 10000,
apprentices completed without grade or date, assessments whose
outcome disagrees with the programme pass mark or whose assessor
is the apprentice's mentor, initiative spend over programme
budget, participation over capacity, closed surveys whose counts
disagree with their responses, absence snapshots with impossible
spells, patterns whose stored metrics disagree with their slots
or that are active with violations, optimisation runs whose
best candidate does not reconcile, and allocated overtime whose
entries do not sum to the pool or exceed caps. Warnings are
states an operator should clear: programmes and patterns still
draft, surveys still open, optimisation runs unadopted, overtime
rounds unallocated.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "people2_programmes",
        "people2_programme_terms",
        "SELECT COUNT(*) AS n FROM people2_programmes"
        " WHERE level < 1 OR level > 7 OR duration_weeks <= 0"
        " OR off_job_target_bps < 0 OR off_job_target_bps > 10000"
        " OR pass_mark_bps < 0 OR pass_mark_bps > 10000"
        " OR mentor_ratio_max <= 0",
        "programmes carry possible levels, durations and ratios",
        "{n} apprenticeship programme(s) with impossible terms",
    ),
    fail(
        "people2_programmes",
        "people2_programme_weights",
        "SELECT COUNT(*) AS n FROM people2_programmes p"
        " WHERE p.status = 'active' AND COALESCE((SELECT SUM(weight_bps)"
        "   FROM people2_milestones m WHERE m.programme_id = p.id"
        "   AND m.status = 'active'), 0) <> 10000",
        "active programmes' milestone weights sum to 10000 bps",
        "{n} active programme(s) whose weights do not sum to 10000",
    ),
    fail(
        "people2_milestones",
        "people2_milestone_bounds",
        "SELECT COUNT(*) AS n FROM people2_milestones m"
        " JOIN people2_programmes p ON p.id = m.programme_id"
        " WHERE m.weight_bps <= 0 OR m.weight_bps > 10000"
        " OR m.due_week < 1 OR m.due_week > p.duration_weeks",
        "milestones fall inside their programme duration",
        "{n} milestone(s) with impossible weight or due week",
    ),
    fail(
        "people2_cohorts",
        "people2_cohort_bounds",
        "SELECT COUNT(*) AS n FROM people2_cohorts WHERE capacity <= 0 OR ends_on < starts_on",
        "cohorts carry possible capacity and dates",
        "{n} cohort(s) with impossible bounds",
    ),
    fail(
        "people2_apprentices",
        "people2_apprentice_completion",
        "SELECT COUNT(*) AS n FROM people2_apprentices"
        " WHERE off_job_minutes < 0 OR on_job_minutes < 0"
        " OR expected_end_on < started_on"
        " OR (status = 'completed' AND (completed_on = '' OR grade = ''"
        "     OR completed_on < started_on OR mentor_id IS NULL))",
        "completed apprentices carry grade, date and mentor",
        "{n} apprentice(s) with impossible completion state",
    ),
    fail(
        "people2_assessments",
        "people2_assessment_outcome",
        "SELECT COUNT(*) AS n FROM people2_assessments a"
        " JOIN people2_apprentices ap ON ap.id = a.apprentice_id"
        " JOIN people2_cohorts c ON c.id = ap.cohort_id"
        " JOIN people2_programmes p ON p.id = c.programme_id"
        " JOIN people2_milestones m ON m.id = a.milestone_id"
        " WHERE m.programme_id <> p.id OR a.score_bps < 0 OR a.score_bps > 10000"
        " OR a.outcome <> CASE WHEN a.score_bps >= p.pass_mark_bps"
        "     THEN 'pass' ELSE 'fail' END"
        " OR (a.status = 'void' AND (a.voided_by = ''"
        "     OR LOWER(a.voided_by) = LOWER(a.created_by)))",
        "assessment outcomes follow the pass mark; voids are second-person",
        "{n} assessment(s) with inexact outcome or void",
    ),
    fail(
        "people2_assessments",
        "people2_assessment_mentor",
        "SELECT COUNT(*) AS n FROM people2_assessments a"
        " JOIN people2_apprentices ap ON ap.id = a.apprentice_id"
        " JOIN people2_mentors m ON m.id = ap.mentor_id"
        " WHERE LOWER(a.assessor) = LOWER(m.worker_code)",
        "mentors never assess their own apprentices",
        "{n} assessment(s) graded by the apprentice's mentor",
    ),
    fail(
        "people2_wellbeing_programmes",
        "people2_wellbeing_budget",
        "SELECT COUNT(*) AS n FROM people2_wellbeing_programmes p"
        " WHERE p.ends_on < p.starts_on OR p.budget_cents < 0"
        " OR (p.budget_cents > 0 AND COALESCE((SELECT SUM(cost_cents)"
        "     FROM people2_initiatives i WHERE i.programme_id = p.id"
        "     AND i.status <> 'cancelled'), 0) > p.budget_cents)",
        "initiative spend stays inside the programme budget",
        "{n} wellbeing programme(s) over budget or misdated",
    ),
    fail(
        "people2_participation",
        "people2_participation_capacity",
        "SELECT COUNT(*) AS n FROM people2_initiatives i"
        " WHERE i.capacity <= 0 OR i.cost_cents < 0"
        " OR (SELECT COUNT(*) FROM people2_participation pa"
        "     WHERE pa.initiative_id = i.id AND pa.attended = 1) > i.capacity"
        " OR EXISTS (SELECT 1 FROM people2_participation pa"
        "     WHERE pa.initiative_id = i.id AND pa.attended = 0"
        "     AND pa.minutes <> 0)",
        "attendance stays inside capacity; absentees have no minutes",
        "{n} initiative(s) with impossible participation",
    ),
    fail(
        "people2_surveys",
        "people2_survey_closure",
        "SELECT COUNT(*) AS n FROM people2_surveys s"
        " WHERE s.scale_max < 2 OR s.closes_on < s.opens_on"
        " OR (s.status = 'closed' AND (s.closed_by = ''"
        "     OR LOWER(s.closed_by) = LOWER(s.created_by)"
        "     OR s.respondent_count <> (SELECT COUNT(*)"
        "         FROM people2_survey_responses r WHERE r.survey_id = s.id)"
        "     OR s.respondent_count = 0"
        "     OR s.mean_bps < 0 OR s.mean_bps > 10000))",
        "closed surveys reconcile to responses, second-person",
        "{n} survey(s) whose closure does not reconcile",
    ),
    fail(
        "people2_survey_answers",
        "people2_survey_answers_bounds",
        "SELECT COUNT(*) AS n FROM people2_survey_answers a"
        " JOIN people2_survey_questions q ON q.id = a.question_id"
        " JOIN people2_surveys s ON s.id = q.survey_id"
        " WHERE a.value < 1 OR a.value > s.scale_max OR q.weight <= 0",
        "answers fall inside the survey scale",
        "{n} survey answer(s) outside the scale",
    ),
    fail(
        "people2_absence_snapshots",
        "people2_absence_bounds",
        "SELECT COUNT(*) AS n FROM people2_absence_snapshots"
        " WHERE scheduled_days <= 0 OR absence_days < 0"
        " OR absence_days > scheduled_days OR absence_spells < 0"
        " OR (absence_days = 0 AND absence_spells > 0)"
        " OR (absence_days > 0 AND absence_spells > absence_days)"
        " OR period_end < period_start",
        "absence snapshots carry possible days and spells",
        "{n} absence snapshot(s) with impossible bounds",
    ),
    fail(
        "people2_shift_patterns",
        "people2_pattern_metrics",
        "SELECT COUNT(*) AS n FROM people2_shift_patterns p"
        " WHERE p.cycle_days <> (SELECT COUNT(*) FROM people2_pattern_slots s"
        "     WHERE s.pattern_id = p.id)"
        " OR p.work_days <> (SELECT COUNT(*) FROM people2_pattern_slots s"
        "     WHERE s.pattern_id = p.id AND s.shift_kind <> 'rest')"
        " OR p.night_shifts <> (SELECT COUNT(*) FROM people2_pattern_slots s"
        "     WHERE s.pattern_id = p.id AND s.shift_kind = 'night')"
        " OR p.work_minutes <> COALESCE((SELECT SUM(duration_minutes)"
        "     FROM people2_pattern_slots s WHERE s.pattern_id = p.id), 0)"
        " OR p.rest_days <> p.cycle_days - p.work_days"
        " OR (p.status = 'active' AND p.violation_count > 0)",
        "pattern metrics reconcile to slots; active patterns comply",
        "{n} shift pattern(s) whose metrics do not reconcile",
    ),
    fail(
        "people2_optimisation_runs",
        "people2_optimisation_best",
        "SELECT COUNT(*) AS n FROM people2_optimisation_runs r"
        " WHERE r.horizon_days <= 0 OR r.team_size <= 0"
        " OR (r.status IN ('completed', 'adopted') AND ("
        "     r.best_pattern_id IS NULL"
        "     OR r.objective_score <> (SELECT MIN(objective_score)"
        "         FROM people2_optimisation_candidates c WHERE c.run_id = r.id)"
        "     OR NOT EXISTS (SELECT 1 FROM people2_optimisation_candidates c"
        "         WHERE c.run_id = r.id AND c.pattern_id = r.best_pattern_id"
        "         AND c.objective_score = r.objective_score"
        "         AND c.shortfall_slots = r.shortfall_slots)))"
        " OR (r.status = 'adopted' AND (r.feasible = 0 OR r.adopted_by = ''"
        "     OR LOWER(r.adopted_by) = LOWER(r.created_by)))",
        "optimisation best candidate reconciles; adoption is second-person",
        "{n} optimisation run(s) whose result does not reconcile",
    ),
    fail(
        "people2_overtime_rounds",
        "people2_overtime_allocation",
        "SELECT COUNT(*) AS n FROM people2_overtime_rounds r"
        " WHERE r.total_minutes <= 0 OR r.period_end < r.period_start"
        " OR (r.status IN ('allocated', 'closed') AND r.allocated_minutes > 0"
        "     AND (r.allocated_minutes <> r.total_minutes"
        "     OR r.allocated_minutes <> COALESCE((SELECT"
        "         SUM(allocated_minutes) FROM people2_overtime_entries e"
        "         WHERE e.round_id = r.id), 0)"
        "     OR r.total_cost_cents <> COALESCE((SELECT SUM(cost_cents)"
        "         FROM people2_overtime_entries e WHERE e.round_id = r.id), 0)))"
        " OR EXISTS (SELECT 1 FROM people2_overtime_entries e"
        "     WHERE e.round_id = r.id AND (e.allocated_minutes < 0"
        "     OR e.allocated_minutes > e.cap_minutes"
        "     OR (e.eligible = 0 AND e.allocated_minutes <> 0)))",
        "allocated overtime sums to the pool, inside caps, eligible only",
        "{n} overtime round(s) whose allocation does not reconcile",
    ),
    warn(
        "people2_programmes",
        "people2_programmes_draft",
        "SELECT COUNT(*) AS n FROM people2_programmes WHERE status = 'draft'",
        "no apprenticeship programmes left in draft",
        "{n} apprenticeship programme(s) still in draft",
    ),
    warn(
        "people2_surveys",
        "people2_surveys_open",
        "SELECT COUNT(*) AS n FROM people2_surveys WHERE status IN ('draft', 'open')",
        "no surveys left unclosed",
        "{n} survey(s) left unclosed",
    ),
    warn(
        "people2_shift_patterns",
        "people2_patterns_draft",
        "SELECT COUNT(*) AS n FROM people2_shift_patterns WHERE status = 'draft'",
        "no shift patterns left in draft",
        "{n} shift pattern(s) still in draft",
    ),
    warn(
        "people2_optimisation_runs",
        "people2_optimisation_unadopted",
        "SELECT COUNT(*) AS n FROM people2_optimisation_runs WHERE status = 'completed'",
        "no optimisation runs left unadopted",
        "{n} optimisation run(s) completed but not adopted",
    ),
    warn(
        "people2_overtime_rounds",
        "people2_overtime_draft",
        "SELECT COUNT(*) AS n FROM people2_overtime_rounds WHERE status = 'draft'",
        "no overtime rounds left unallocated",
        "{n} overtime round(s) left unallocated",
    ),
)


def people2_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
