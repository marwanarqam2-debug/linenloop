"""Production-engineering tables. Composed into the snapshot spec.

Tunnel models, changeover rules, sequence plans, time studies, line
balances and the OEE loss tree all travel with an export: a restored
database should keep the standards and loss history its reports were
judged against. Declaration order respects the foreign keys --
``tunnel_washers`` before its compartments and runs, plans
before their lines, studies before observations.
"""

from __future__ import annotations

from linenloop.records import column_tuple

_CODED = ("id", "code")
_ACTOR_CREATED = ("actor", "created_at")
_STATUS_CREATED = ("status", "created_at")

TABLES: dict[str, tuple[str, ...]] = {
    "tunnel_washers": (
        *_CODED,
        "machine_id",
        "name",
        "transfer_seconds",
        "batch_capacity_grams",
        *_STATUS_CREATED,
    ),
    "tunnel_compartments": column_tuple(
        "id tunnel_id position name kind min_dwell_seconds capacity_grams status"
    ),
    "tunnel_runs": (
        *_CODED,
        "tunnel_id",
        "program",
        "batch_grams",
        "status",
        "actor",
        "created_at",
        "finished_at",
    ),
    "tunnel_run_batches": column_tuple(
        "id run_id sequence batch_code compartment_position status transfers entered_at exited_at "
    ),
    "changeover_rules": column_tuple(
        "id plant_id from_program to_program from_soil to_soil setup_minutes "
        "rinse_required actor updated_at "
    ),
    "sequence_plans": (
        *_CODED,
        "plant_id",
        "machine_id",
        "status",
        "method",
        "start_program",
        "start_soil",
        "tardiness_weight",
        "job_count",
        "fifo_makespan_minutes",
        "fifo_changeover_minutes",
        "fifo_objective_minutes",
        "makespan_minutes",
        "changeover_minutes",
        "processing_minutes",
        "idle_minutes",
        "tardiness_minutes",
        "late_jobs",
        "objective_minutes",
        "saving_minutes",
        *_ACTOR_CREATED,
    ),
    "sequence_plan_lines": column_tuple(
        "id plan_id position batch_code program soil_class processing_minutes "
        "setup_minutes start_offset_minutes finish_offset_minutes due_offset_minutes "
        "tardiness_minutes "
    ),
    "labour_operations": (
        *_CODED,
        "plant_id",
        "name",
        "unit",
        "standard_milli_minutes",
        *_STATUS_CREATED,
    ),
    "time_studies": (
        *_CODED,
        "operation_id",
        "staff_id",
        "studied_on",
        "rating_bps",
        "allowance_bps",
        "outlier_method",
        "status",
        "observed_mean_milli_minutes",
        "normal_milli_minutes",
        "standard_milli_minutes",
        "included_count",
        "excluded_count",
        "actor",
        "created_at",
        "finalised_at",
    ),
    "time_study_observations": column_tuple(
        "id study_id sequence observed_milli_minutes rating_bps excluded exclude_reason notes "
    ),
    "labour_standard_history": column_tuple(
        "id operation_id study_id old_milli_minutes new_milli_minutes actor changed_at"
    ),
    "line_balance_studies": (
        *_CODED,
        "plant_id",
        "name",
        "available_minutes",
        "demand_units",
        "takt_milli_minutes",
        "stations_used",
        "theoretical_stations",
        "balance_efficiency_bps",
        "idle_milli_minutes",
        "bottleneck_station",
        "method",
        "status",
        "actor",
        "created_at",
        "balanced_at",
    ),
    "line_tasks": column_tuple(
        "id study_id code name standard_milli_minutes predecessors operation_code"
    ),
    "line_assignments": column_tuple("id study_id task_code station_number position"),
    "oee_loss_categories": (*_CODED, "parent_code", "name", "kind", "is_planned", *_STATUS_CREATED),
    "oee_events": (
        *_CODED,
        "machine_id",
        "category_code",
        "started_at",
        "ended_at",
        "minutes",
        "notes",
        *_ACTOR_CREATED,
    ),
    "oee_runs": (
        *_CODED,
        "machine_id",
        "period_start",
        "period_end",
        "planned_minutes",
        "ideal_cycle_milli_minutes",
        "total_pieces",
        "good_pieces",
        "rewash_pieces",
        "reject_pieces",
        "availability_bps",
        "performance_bps",
        "quality_bps",
        "oee_bps",
        "status",
        "actor",
        "created_at",
        "finalised_at",
    ),
}
