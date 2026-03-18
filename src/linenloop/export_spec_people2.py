"""People II tables. Composed into the snapshot spec (export v64).

Parents before children so import satisfies foreign keys:
programmes and milestones, cohorts, mentors, apprentices and
assessments, wellbeing programmes with initiatives and
participation, surveys with questions, responses, answers and
dimension summaries, absence snapshots, shift patterns with
slots, optimisation runs with candidates, then overtime rounds
with entries. Every column travels -- computed fatigue, survey
scores, optimisation objectives and fairness metrics are the
record, and the slots, answers and entries beneath them travel
too so every number can be recomputed after import. There are
no credentials in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "people2_programmes": column_tuple(
        "id code name trade level duration_weeks off_job_target_bps "
        "mentor_ratio_max pass_mark_bps status created_by created_at"
    ),
    "people2_milestones": column_tuple(
        "id code programme_id name sequence due_week weight_bps kind status created_by created_at"
    ),
    "people2_cohorts": column_tuple(
        "id code programme_id name starts_on ends_on capacity status created_by created_at"
    ),
    "people2_mentors": column_tuple(
        "id code worker_code name trade max_mentees qualified_on status created_by created_at"
    ),
    "people2_apprentices": column_tuple(
        "id code cohort_id worker_code mentor_id started_on expected_end_on "
        "off_job_minutes on_job_minutes status completed_on grade created_by "
        "created_at"
    ),
    "people2_assessments": column_tuple(
        "id code apprentice_id milestone_id attempt_no assessed_on assessor "
        "score_bps outcome status voided_by created_by created_at"
    ),
    "people2_wellbeing_programmes": column_tuple(
        "id code name kind starts_on ends_on budget_cents target_participants "
        "status created_by created_at"
    ),
    "people2_initiatives": column_tuple(
        "id code programme_id name kind scheduled_on capacity cost_cents "
        "status created_by created_at"
    ),
    "people2_participation": column_tuple("id initiative_id worker_code attended minutes"),
    "people2_surveys": column_tuple(
        "id code programme_id name scale_max opens_on closes_on "
        "respondent_count mean_bps status closed_by closed_on created_by "
        "created_at"
    ),
    "people2_survey_questions": column_tuple(
        "id survey_id sequence dimension prompt reverse_scored weight"
    ),
    "people2_survey_responses": column_tuple("id survey_id worker_code submitted_on total_bps"),
    "people2_survey_answers": column_tuple("id response_id question_id value"),
    "people2_survey_dimensions": column_tuple("id survey_id dimension mean_bps answer_count"),
    "people2_absence_snapshots": column_tuple(
        "id code worker_code period_start period_end scheduled_days "
        "absence_days absence_spells status created_by created_at"
    ),
    "people2_shift_patterns": column_tuple(
        "id code name anchor_weekday cycle_days work_days rest_days "
        "night_shifts weekend_work_days work_minutes avg_weekly_minutes "
        "max_consecutive_work max_consecutive_nights min_rest_minutes "
        "fatigue_points max_consecutive_work_limit min_rest_limit_minutes "
        "max_nights_limit max_weekly_minutes_limit violation_count status "
        "created_by created_at"
    ),
    "people2_pattern_slots": column_tuple(
        "id pattern_id day_index shift_kind start_minute duration_minutes"
    ),
    "people2_optimisation_runs": column_tuple(
        "id code name horizon_days team_size demand_early demand_late "
        "demand_night max_fatigue_points method best_pattern_id feasible "
        "shortfall_slots surplus_slots objective_score status adopted_by "
        "adopted_on created_by created_at"
    ),
    "people2_optimisation_candidates": column_tuple(
        "id run_id pattern_id method feasible shortfall_slots surplus_slots "
        "night_variance_milli weekend_variance_milli fatigue_points "
        "objective_score offsets"
    ),
    "people2_overtime_rounds": column_tuple(
        "id code name period_start period_end total_minutes allocated_minutes "
        "total_cost_cents max_total_minutes min_total_minutes variance_milli "
        "gini_bps status created_by created_at"
    ),
    "people2_overtime_entries": column_tuple(
        "id round_id worker_code eligible cap_minutes prior_minutes "
        "allocated_minutes rate_cents_per_hour cost_cents"
    ),
}
