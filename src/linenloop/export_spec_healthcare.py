"""Healthcare tables. Composed into the snapshot spec.

Protocols, compliance evidence, pack histories, theatre cases and
outbreak records travel with an export. Parents precede children:
outbreaks before compliance checks, cycles before citing packs."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "ward_protocols": column_tuple(
        "id code customer_id site_id ward_type name required_program bed_count "
        "change_frequency_hours max_turnaround_hours barrier_required sterile_required "
        "enhanced surcharge_cents_per_kg audit_interval_days effective_from status "
        "created_by created_at activated_at retired_at "
    ),
    "protocol_requirements": column_tuple(
        "protocol_id item_id quantity_per_day min_stock sterile_item"
    ),
    "sterile_pack_types": column_tuple(
        "id code name method shelf_life_days price_cents storage_min_c_x10 "
        "storage_max_c_x10 description status created_by created_at "
    ),
    "pack_type_lines": column_tuple("pack_type_id item_id quantity"),
    "sterilisation_cycles": column_tuple(
        "id code method steriliser_label capacity_packs status started_at finished_at "
        "temperature_c_x10 pressure_kpa duration_minutes indicator_result cost_cents "
        "operator failure_reason created_at "
    ),
    "sterile_packs": column_tuple(
        "id code pack_type_id status assembled_on wash_batch_id sterilised_at "
        "expires_on last_cycle_id cycle_count last_cycle_cost_cents holder_customer_id "
        "holder_site_id issued_at opened_at quarantine_reason created_by created_at "
    ),
    "cycle_packs": column_tuple("cycle_id pack_id result allocated_cents"),
    "pack_events": column_tuple(
        "id pack_id event from_status to_status reference detail actor occurred_at created_at "
    ),
    "pack_recalls": column_tuple(
        "id code reason severity status cycle_id pack_type_id customer_id "
        "sterilised_from sterilised_to initiated_by initiated_at contained_at closed_by "
        "closed_at created_at "
    ),
    "recall_lines": column_tuple(
        "recall_id pack_id disposition disposition_note decided_by decided_at pack_value_cents "
    ),
    "procedure_types": column_tuple(
        "id code name specialty duration_minutes turnover_minutes status created_by created_at "
    ),
    "procedure_pack_lines": column_tuple("procedure_id pack_type_id quantity mandatory"),
    "theatre_cases": column_tuple(
        "id code customer_id site_id procedure_id scheduled_at theatre_label case_ref "
        "urgency estimated_minutes status started_at completed_at actual_minutes "
        "consumed_cents waste_cents cancel_reason created_by created_at "
    ),
    "case_pack_allocations": column_tuple(
        "case_id pack_id status allocated_at opened_at closed_at pack_value_cents"
    ),
    "outbreaks": column_tuple(
        "id code customer_id site_id ward_type pathogen_kind organism severity status "
        "declared_by declared_at incident_id enhanced_protocol_id enhanced_activated_at "
        "enhanced_deactivated_at min_clearance_days required_clearance_checks "
        "contained_at cleared_at closed_at clearance_note close_summary "
        "response_cost_cents created_at "
    ),
    "outbreak_actions": column_tuple(
        "id outbreak_id kind status due_at done_at done_by note cost_cents"
    ),
    "compliance_checks": column_tuple(
        "id code protocol_id delivery_id wash_batch_id outbreak_id checked_at "
        "checked_by result status score_bps checked_quantity noncompliant_quantity "
        "notes created_at closed_at "
    ),
    "compliance_findings": column_tuple(
        "id check_id rule severity item_id expected observed detail status resolved_by "
        "resolved_at resolution "
    ),
    "stock_quarantines": column_tuple(
        "id code item_id customer_id site_id outbreak_id source_location quantity "
        "unit_value_cents total_value_cents reason status quarantined_by quarantined_at "
        "disposition decided_by decided_at decision_note created_at "
    ),
}
