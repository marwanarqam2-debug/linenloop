"""Construction tables. Composed into the snapshot spec (export v54).

Parents before children so import satisfies foreign keys: sites,
crews and workers, garment issues and PPE checks, hire items,
contracts and inspections, subcontractors, batches and their
quality checks, welfare units and services, then site charges and
their allocation lines. Every column travels -- settlements and
charges are the record, and there are no credentials in this round
to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "construction_sites": column_tuple(
        "id code customer_id plant_id name phase soil_class"
        " exchange_cadence_days starts_on ends_on status created_by created_at"
    ),
    "construction_crews": column_tuple(
        "id code site_id trade name headcount status created_by created_at"
    ),
    "construction_workers": column_tuple(
        "id code crew_id name garment_size ppe_profile status created_by created_at"
    ),
    "construction_garment_issues": column_tuple(
        "id code worker_id item_id quantity soil_class surcharge_bps"
        " unit_charge_cents replacement_cents issued_on due_on returned_on"
        " returned_quantity lost_quantity late_days base_cents surcharge_cents"
        " lost_cents late_cents charge_cents status created_by created_at"
    ),
    "construction_ppe_checks": column_tuple(
        "id code worker_id ppe_kind checked_on expires_on result status created_by created_at"
    ),
    "construction_hire_items": column_tuple(
        "id code plant_id name category daily_rate_cents deposit_cents"
        " replacement_cents status created_by created_at"
    ),
    "construction_hire_contracts": column_tuple(
        "id code site_id hire_item_id starts_on due_on returned_on"
        " daily_rate_cents deposit_cents hire_days hire_cents damage_cents"
        " loss_cents total_cents deposit_applied_cents balance_due_cents"
        " deposit_refund_cents status created_by settled_by settled_on created_at"
    ),
    "construction_hire_inspections": column_tuple(
        "id code contract_id kind condition damage_cents loss_cents"
        " inspected_on inspector notes created_by created_at"
    ),
    "construction_subcontractors": column_tuple(
        "id code name speciality capacity_pieces_per_day rate_cents_per_piece"
        " retention_bps quality_threshold_bps status created_by created_at"
    ),
    "construction_sub_batches": column_tuple(
        "id code subcontractor_id site_id pieces soil_class"
        " rate_cents_per_piece sent_on due_on returned_on returned_pieces"
        " rejected_pieces accepted_pieces defect_bps gross_cents"
        " deduction_cents retention_cents net_cents status created_by"
        " settled_by settled_on created_at"
    ),
    "construction_sub_checks": column_tuple(
        "id code batch_id sample_pieces defects defect_bps verdict checked_on"
        " checker notes created_by created_at"
    ),
    "construction_welfare_units": column_tuple(
        "id code site_id kind name capacity service_cadence_days towel_par"
        " consumable_cents_per_service service_cents installed_on"
        " last_serviced_on next_service_on status created_by created_at"
    ),
    "construction_welfare_services": column_tuple(
        "id code unit_id serviced_on towels_exchanged consumables_cents"
        " service_cents total_cents next_service_on status created_by created_at"
    ),
    "construction_site_charges": column_tuple(
        "id code site_id period_start period_end description total_cents"
        " allocated_cents status created_by allocated_by allocated_on created_at"
    ),
    "construction_cost_allocations": column_tuple(
        "id charge_id crew_id headcount share_bps amount_cents"
    ),
}
