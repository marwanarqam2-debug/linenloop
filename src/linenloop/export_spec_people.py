"""People, quality and safety tables. Composed into the snapshot spec by export_spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "staff": column_tuple(
        "id code name role plant_id email phone employment_kind hourly_rate_cents "
        "weekly_contract_minutes annual_leave_days licence_class licence_expires_on "
        "medical_expires_on started_on ended_on status created_at "
    ),
    "staff_leave": column_tuple(
        "id staff_id kind starts_on ends_on status reason decided_by created_at"
    ),
    "training_courses": column_tuple("id code name validity_days required_roles status created_at"),
    "training_records": column_tuple(
        "id staff_id course_id completed_on expires_on assessor result created_at"
    ),
    "roster_shifts": column_tuple(
        "id code staff_id plant_id role starts_at ends_at break_minutes route_id "
        "vehicle_id status notes created_at "
    ),
    "defect_codes": column_tuple("id code name category severity status created_at"),
    "inspections": column_tuple(
        "id code plant_id item_id batch_id lot_size sample_size accept_number "
        "reject_number aql_basis_points inspector inspected_on status decision "
        "disposition notes created_at "
    ),
    "inspection_defects": column_tuple("inspection_id defect_code_id quantity"),
    "incidents": column_tuple(
        "id code kind severity plant_id staff_id occurred_at location description "
        "status reported_by investigation root_cause closed_at created_at "
    ),
    "corrective_actions": column_tuple(
        "id code incident_id description owner_staff_id due_on status completed_at "
        "completed_by verified_by verified_at evidence created_at "
    ),
}
