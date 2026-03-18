"""Schema migration v69: people II -- development, wellbeing, patterns.

People I registered staff, training courses and roster shifts, and
the workforce round assessed skills against requirements and priced
the cheapest overtime cover. None of that develops anyone: this
round adds apprenticeship programmes (weighted milestones, cohorts,
mentors with capacity, graded assessments, off-the-job ratios),
wellbeing programmes (initiatives, participation, surveys scored
exactly by dimension, absence snapshots linked back to
participation), shift-pattern templates (a repeating cycle of
early/late/night/rest slots with fatigue points, rest and rotation
rules), pattern optimisation runs (offset distributions searched
exactly or by deterministic local search against coverage, fatigue
and fairness), and overtime rounds allocated to equalise worker
totals under caps rather than to minimise cost.

Money is integer USD cents, ratios basis points, durations whole
minutes and variances milli-units; no float is ever stored. Worker
references are coded strings validated in the domain, not foreign
keys, so these development records stand independent of the
operational staff register they summarise.
"""

from __future__ import annotations

PEOPLE2_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        69,
        """
        CREATE TABLE people2_programmes (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, trade TEXT NOT NULL,
            level INTEGER NOT NULL DEFAULT 2, duration_weeks INTEGER NOT NULL,
            off_job_target_bps INTEGER NOT NULL DEFAULT 2000,
            mentor_ratio_max INTEGER NOT NULL DEFAULT 4,
            pass_mark_bps INTEGER NOT NULL DEFAULT 5000, status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_programmes_status
            ON people2_programmes(status, trade);
        CREATE TABLE people2_milestones (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES people2_programmes(id), name TEXT NOT NULL,
            sequence INTEGER NOT NULL, due_week INTEGER NOT NULL,
            weight_bps INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'practical',
            status TEXT NOT NULL DEFAULT 'active', created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (programme_id, sequence)
        );
        CREATE INDEX idx_people2_milestones_programme
            ON people2_milestones(programme_id, sequence);
        CREATE TABLE people2_cohorts (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES people2_programmes(id), name TEXT NOT NULL,
            starts_on TEXT NOT NULL, ends_on TEXT NOT NULL,
            capacity INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_cohorts_programme
            ON people2_cohorts(programme_id, status, starts_on);
        CREATE TABLE people2_mentors (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            worker_code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
            trade TEXT NOT NULL, max_mentees INTEGER NOT NULL DEFAULT 4,
            qualified_on TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_mentors_status ON people2_mentors(status, trade);
        CREATE TABLE people2_apprentices (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            cohort_id INTEGER NOT NULL REFERENCES people2_cohorts(id),
            worker_code TEXT NOT NULL, mentor_id INTEGER REFERENCES people2_mentors(id),
            started_on TEXT NOT NULL, expected_end_on TEXT NOT NULL,
            off_job_minutes INTEGER NOT NULL DEFAULT 0,
            on_job_minutes INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'enrolled',
            completed_on TEXT NOT NULL DEFAULT '', grade TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE (cohort_id, worker_code)
        );
        CREATE INDEX idx_people2_apprentices_cohort
            ON people2_apprentices(cohort_id, status);
        CREATE INDEX idx_people2_apprentices_mentor
            ON people2_apprentices(mentor_id, status);
        CREATE TABLE people2_assessments (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            apprentice_id INTEGER NOT NULL REFERENCES people2_apprentices(id),
            milestone_id INTEGER NOT NULL REFERENCES people2_milestones(id),
            attempt_no INTEGER NOT NULL, assessed_on TEXT NOT NULL,
            assessor TEXT NOT NULL, score_bps INTEGER NOT NULL,
            outcome TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'recorded',
            voided_by TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (apprentice_id, milestone_id, attempt_no)
        );
        CREATE INDEX idx_people2_assessments_apprentice
            ON people2_assessments(apprentice_id, milestone_id, attempt_no);
        CREATE TABLE people2_wellbeing_programmes (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, kind TEXT NOT NULL,
            starts_on TEXT NOT NULL, ends_on TEXT NOT NULL,
            budget_cents INTEGER NOT NULL DEFAULT 0,
            target_participants INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft', created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_wellbeing_status
            ON people2_wellbeing_programmes(status, kind);
        CREATE TABLE people2_initiatives (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL
                REFERENCES people2_wellbeing_programmes(id),
            name TEXT NOT NULL, kind TEXT NOT NULL,
            scheduled_on TEXT NOT NULL, capacity INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_initiatives_programme
            ON people2_initiatives(programme_id, scheduled_on);
        CREATE TABLE people2_participation (
            id INTEGER PRIMARY KEY,
            initiative_id INTEGER NOT NULL REFERENCES people2_initiatives(id),
            worker_code TEXT NOT NULL, attended INTEGER NOT NULL DEFAULT 1,
            minutes INTEGER NOT NULL DEFAULT 0,
            UNIQUE (initiative_id, worker_code)
        );
        CREATE INDEX idx_people2_participation_worker
            ON people2_participation(worker_code, attended);
        CREATE TABLE people2_surveys (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER REFERENCES people2_wellbeing_programmes(id),
            name TEXT NOT NULL, scale_max INTEGER NOT NULL DEFAULT 5,
            opens_on TEXT NOT NULL, closes_on TEXT NOT NULL,
            respondent_count INTEGER NOT NULL DEFAULT 0, mean_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft', closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_surveys_status ON people2_surveys(status, closes_on);
        CREATE TABLE people2_survey_questions (
            id INTEGER PRIMARY KEY, survey_id INTEGER NOT NULL REFERENCES people2_surveys(id),
            sequence INTEGER NOT NULL, dimension TEXT NOT NULL,
            prompt TEXT NOT NULL, reverse_scored INTEGER NOT NULL DEFAULT 0,
            weight INTEGER NOT NULL DEFAULT 1,
            UNIQUE (survey_id, sequence)
        );
        CREATE INDEX idx_people2_questions_survey
            ON people2_survey_questions(survey_id, dimension);
        CREATE TABLE people2_survey_responses (
            id INTEGER PRIMARY KEY, survey_id INTEGER NOT NULL REFERENCES people2_surveys(id),
            worker_code TEXT NOT NULL, submitted_on TEXT NOT NULL,
            total_bps INTEGER NOT NULL DEFAULT 0,
            UNIQUE (survey_id, worker_code)
        );
        CREATE INDEX idx_people2_responses_survey
            ON people2_survey_responses(survey_id, submitted_on);
        CREATE TABLE people2_survey_answers (
            id INTEGER PRIMARY KEY,
            response_id INTEGER NOT NULL REFERENCES people2_survey_responses(id),
            question_id INTEGER NOT NULL REFERENCES people2_survey_questions(id),
            value INTEGER NOT NULL,
            UNIQUE (response_id, question_id)
        );
        CREATE INDEX idx_people2_answers_question
            ON people2_survey_answers(question_id, response_id);
        CREATE TABLE people2_survey_dimensions (
            id INTEGER PRIMARY KEY, survey_id INTEGER NOT NULL REFERENCES people2_surveys(id),
            dimension TEXT NOT NULL, mean_bps INTEGER NOT NULL DEFAULT 0,
            answer_count INTEGER NOT NULL DEFAULT 0,
            UNIQUE (survey_id, dimension)
        );
        CREATE TABLE people2_absence_snapshots (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            worker_code TEXT NOT NULL, period_start TEXT NOT NULL,
            period_end TEXT NOT NULL, scheduled_days INTEGER NOT NULL,
            absence_days INTEGER NOT NULL DEFAULT 0, absence_spells INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recorded', created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (worker_code, period_start, period_end)
        );
        CREATE INDEX idx_people2_absence_period
            ON people2_absence_snapshots(period_start, period_end);
        CREATE TABLE people2_shift_patterns (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, anchor_weekday INTEGER NOT NULL DEFAULT 0,
            cycle_days INTEGER NOT NULL, work_days INTEGER NOT NULL DEFAULT 0,
            rest_days INTEGER NOT NULL DEFAULT 0, night_shifts INTEGER NOT NULL DEFAULT 0,
            weekend_work_days INTEGER NOT NULL DEFAULT 0,
            work_minutes INTEGER NOT NULL DEFAULT 0,
            avg_weekly_minutes INTEGER NOT NULL DEFAULT 0,
            max_consecutive_work INTEGER NOT NULL DEFAULT 0,
            max_consecutive_nights INTEGER NOT NULL DEFAULT 0,
            min_rest_minutes INTEGER NOT NULL DEFAULT 0,
            fatigue_points INTEGER NOT NULL DEFAULT 0,
            max_consecutive_work_limit INTEGER NOT NULL DEFAULT 6,
            min_rest_limit_minutes INTEGER NOT NULL DEFAULT 660,
            max_nights_limit INTEGER NOT NULL DEFAULT 4,
            max_weekly_minutes_limit INTEGER NOT NULL DEFAULT 2880,
            violation_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_patterns_status
            ON people2_shift_patterns(status, fatigue_points);
        CREATE TABLE people2_pattern_slots (
            id INTEGER PRIMARY KEY,
            pattern_id INTEGER NOT NULL REFERENCES people2_shift_patterns(id),
            day_index INTEGER NOT NULL, shift_kind TEXT NOT NULL,
            start_minute INTEGER NOT NULL DEFAULT 0,
            duration_minutes INTEGER NOT NULL DEFAULT 0,
            UNIQUE (pattern_id, day_index)
        );
        CREATE INDEX idx_people2_slots_pattern
            ON people2_pattern_slots(pattern_id, day_index);
        CREATE TABLE people2_optimisation_runs (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, horizon_days INTEGER NOT NULL,
            team_size INTEGER NOT NULL, demand_early INTEGER NOT NULL DEFAULT 0,
            demand_late INTEGER NOT NULL DEFAULT 0, demand_night INTEGER NOT NULL DEFAULT 0,
            max_fatigue_points INTEGER NOT NULL DEFAULT 100000, method TEXT NOT NULL DEFAULT '',
            best_pattern_id INTEGER REFERENCES people2_shift_patterns(id),
            feasible INTEGER NOT NULL DEFAULT 0, shortfall_slots INTEGER NOT NULL DEFAULT 0,
            surplus_slots INTEGER NOT NULL DEFAULT 0,
            objective_score INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft',
            adopted_by TEXT NOT NULL DEFAULT '', adopted_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_optimisation_status
            ON people2_optimisation_runs(status, feasible);
        CREATE TABLE people2_optimisation_candidates (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES people2_optimisation_runs(id),
            pattern_id INTEGER NOT NULL REFERENCES people2_shift_patterns(id),
            method TEXT NOT NULL, feasible INTEGER NOT NULL DEFAULT 0,
            shortfall_slots INTEGER NOT NULL DEFAULT 0,
            surplus_slots INTEGER NOT NULL DEFAULT 0,
            night_variance_milli INTEGER NOT NULL DEFAULT 0,
            weekend_variance_milli INTEGER NOT NULL DEFAULT 0,
            fatigue_points INTEGER NOT NULL DEFAULT 0,
            objective_score INTEGER NOT NULL DEFAULT 0, offsets TEXT NOT NULL DEFAULT '',
            UNIQUE (run_id, pattern_id)
        );
        CREATE INDEX idx_people2_candidates_run
            ON people2_optimisation_candidates(run_id, objective_score);
        CREATE TABLE people2_overtime_rounds (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, period_start TEXT NOT NULL,
            period_end TEXT NOT NULL, total_minutes INTEGER NOT NULL,
            allocated_minutes INTEGER NOT NULL DEFAULT 0,
            total_cost_cents INTEGER NOT NULL DEFAULT 0,
            max_total_minutes INTEGER NOT NULL DEFAULT 0,
            min_total_minutes INTEGER NOT NULL DEFAULT 0,
            variance_milli INTEGER NOT NULL DEFAULT 0, gini_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft', created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_people2_overtime_status
            ON people2_overtime_rounds(status, period_start);
        CREATE TABLE people2_overtime_entries (
            id INTEGER PRIMARY KEY,
            round_id INTEGER NOT NULL REFERENCES people2_overtime_rounds(id),
            worker_code TEXT NOT NULL, eligible INTEGER NOT NULL DEFAULT 1,
            cap_minutes INTEGER NOT NULL DEFAULT 0, prior_minutes INTEGER NOT NULL DEFAULT 0,
            allocated_minutes INTEGER NOT NULL DEFAULT 0,
            rate_cents_per_hour INTEGER NOT NULL DEFAULT 0,
            cost_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (round_id, worker_code)
        );
        CREATE INDEX idx_people2_overtime_entries_worker
            ON people2_overtime_entries(worker_code, round_id);
        """,
    ),
)
