"""Circular tables. Composed into the snapshot spec (export v72).

Parents before children so import satisfies foreign keys:
partners and lots first, then their fibre rows, sorting runs with
outcomes, shipments with custody handovers, output batches, EPR
obligations with placements, and the claims drawn on output.
Every column travels -- capacity windows, share caps, custody
seals, discrepancy notes, fee discounts and verification stamps
are the provenance record a snapshot must not drop.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "circular_partners": column_tuple(
        "id code name process_kind country_code capacity_grams "
        "capacity_start_on capacity_end_on certification_ref "
        "certified_until_on status created_by created_at"
    ),
    "circular_lots": column_tuple(
        "id code source_kind origin_code received_on total_grams "
        "item_count status sealed_by sealed_on closed_on "
        "created_by created_at"
    ),
    "circular_partner_fibres": column_tuple("id partner_id fibre_kind max_share_bps"),
    "circular_lot_fibres": column_tuple("id lot_id fibre_kind share_bps"),
    "circular_sorting_runs": column_tuple(
        "id code lot_id sorted_on operator_code status outcome_grams "
        "landfill_grams diversion_bps completed_by completed_on "
        "created_by created_at"
    ),
    "circular_sorting_outcomes": column_tuple("id run_id outcome_kind grams destination_code"),
    "circular_shipments": column_tuple(
        "id code lot_id partner_id stream_kind grams "
        "transport_cost_cents planned_on due_on status dispatched_by "
        "dispatched_on vehicle_ref received_by received_on "
        "received_grams discrepancy_grams discrepancy_note "
        "abandon_reason created_by created_at"
    ),
    "circular_custody": column_tuple(
        "id shipment_id seq from_party to_party handed_on grams seal_ref recorded_by created_at"
    ),
    "circular_output_batches": column_tuple(
        "id code shipment_id fibre_kind produced_on input_grams "
        "gross_grams contamination_grams net_grams yield_bps "
        "evidence_ref status verified_by verified_on "
        "rejection_reason created_by created_at"
    ),
    "circular_epr_obligations": column_tuple(
        "id code market_code category period_start_on period_end_on "
        "rate_cents_per_kg recycled_share_bps discount_bps "
        "placed_grams fee_cents status accrued_by accrued_on "
        "settled_by settled_on settlement_ref paid_cents "
        "created_by created_at"
    ),
    "circular_epr_placements": column_tuple(
        "id obligation_id placed_on grams reference recorded_by created_at"
    ),
    "circular_claims": column_tuple(
        "id code output_batch_id claim_kind product_ref "
        "period_start_on period_end_on product_grams claimed_grams "
        "content_bps evidence_ref status verified_by verified_on "
        "published_on rejection_reason created_by created_at"
    ),
}
