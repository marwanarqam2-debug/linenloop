"""Defence and emergency-services tables. Composed into the snapshot.

Parents before children so import satisfies foreign keys: units,
contracts and their lines, kits and deployments, uniform programmes,
issues and decon batches, stockpiles with lines and movements,
relief operations with demands, allocations, and readiness
snapshots. Wearer references are operator attribution, not
credentials, so every column travels.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "defence_units": column_tuple(
        "id code customer_id name kind personnel location status created_by created_at"
    ),
    "defence_contracts": column_tuple(
        "id code unit_id kind starts_on ends_on turnaround_hours urgency_bps"
        " min_charge_cents status created_by created_at"
    ),
    "defence_contract_lines": column_tuple(
        "id contract_id item_id unit_price_cents replacement_cents par_pieces"
    ),
    "defence_kits": column_tuple(
        "id code contract_id unit_id name spare_bps status created_by created_at"
    ),
    "defence_kit_lines": column_tuple("id kit_id item_id qty_per_person"),
    "defence_deployments": column_tuple(
        "id code kit_id unit_id contract_id personnel starts_on ends_on damage_bps"
        " status required_pieces issued_pieces wash_cents replacement_cents"
        " damage_cents loss_cents late_cents charges_cents issued_on closed_on"
        " created_by created_at"
    ),
    "defence_deployment_lines": column_tuple(
        "id deployment_id item_id required_qty issued_qty returned_good damaged lost"
        " unit_price_cents replacement_cents"
    ),
    "defence_uniform_programmes": column_tuple(
        "id code unit_id contract_id name wearers sets_per_wearer turnaround_days"
        " decon_protocol damage_bps status created_by created_at"
    ),
    "defence_programme_lines": column_tuple("id programme_id item_id qty_per_set"),
    "defence_issues": column_tuple(
        "id code programme_id unit_id wearer_ref sets issued_on due_on returned_on"
        " status pieces accounted_pieces contaminated_pieces value_cents"
        " charges_cents created_by created_at"
    ),
    "defence_issue_lines": column_tuple(
        "id issue_id item_id issued_qty returned_good contaminated damaged lost"
        " unit_price_cents replacement_cents"
    ),
    "defence_decon_batches": column_tuple(
        "id code issue_id unit_id contaminant protocol pieces cleared failed"
        " disposed cost_cents_per_piece total_cost_cents status completed_on"
        " created_by created_at completed_by"
    ),
    "defence_stockpiles": column_tuple(
        "id code name kind location capacity_pieces status created_by created_at"
    ),
    "defence_stockpile_lines": column_tuple(
        "id stockpile_id item_id target_pieces on_hand reserved unit_cost_cents"
    ),
    "defence_stockpile_movements": column_tuple(
        "id stockpile_id item_id kind quantity on_date reference actor created_at"
    ),
    "defence_relief_ops": column_tuple(
        "id code name kind location beneficiaries priority starts_on status created_by created_at"
    ),
    "defence_relief_demands": column_tuple("id op_id item_id needed allocated delivered"),
    "defence_allocations": column_tuple(
        "id code stockpile_id item_id on_date available total_allocated status"
        " dispatched_on created_by created_at"
    ),
    "defence_allocation_lines": column_tuple("id allocation_id op_id requested weight allocated"),
    "defence_readiness": column_tuple(
        "id code as_of overall_bps status generated_by created_at published_by published_on"
    ),
    "defence_readiness_lines": column_tuple(
        "id readiness_id dimension numerator denominator score_bps weight"
    ),
}
