"""Civic tables. Composed into the snapshot spec (export v60).

Parents before children so import satisfies foreign keys: budget
years and frameworks first (call-offs, programmes, lots, KPIs and
spend entries all reference them), then call-offs with their
lines, housing programmes with voids and tenancy packs, lots with
bids, KPIs with their measured periods, disclosure packs with
their items, and finally budget allocations and spend entries.
Every column travels -- award, credit and disclosure history are
the record, and there are no credentials or personal data in this
round to exclude. Authority, property and tenancy references are
coded strings, so these tables import without depending on the
operational records they summarise.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "civic_budget_years": column_tuple(
        "id code authority_code label starts_on ends_on budget_cents "
        "committed_cents spent_cents status created_by created_at"
    ),
    "civic_frameworks": column_tuple(
        "id code name authority_code authority_kind starts_on ends_on "
        "ceiling_cents committed_cents status created_by created_at"
    ),
    "civic_calloffs": column_tuple(
        "id code framework_id budget_year_id title service_kind starts_on ends_on "
        "value_cents delivered_cents status activated_on completed_on "
        "created_by created_at"
    ),
    "civic_calloff_lines": column_tuple(
        "id calloff_id item_code description quantity unit_price_cents line_cents"
    ),
    "civic_housing_programmes": column_tuple(
        "id code name landlord_code framework_id starts_on ends_on homes_count "
        "pack_unit_cents void_unit_cents packs_issued voids_completed charged_cents "
        "status created_by created_at"
    ),
    "civic_voids": column_tuple(
        "id code programme_id property_code void_on started_on ready_on relet_on "
        "turnaround_days charge_cents status created_by created_at"
    ),
    "civic_tenancy_packs": column_tuple(
        "id code programme_id property_code tenancy_code issued_on items_count "
        "charge_cents refund_cents closed_on closed_by status created_by created_at"
    ),
    "civic_lots": column_tuple(
        "id code name authority_code framework_id category estimated_cents "
        "price_weight_bps quality_weight_bps social_weight_bps closes_on status "
        "evaluated_on awarded_bid_code awarded_cents awarded_by awarded_on "
        "created_by created_at"
    ),
    "civic_bids": column_tuple(
        "id code lot_id bidder_code bidder_name price_cents quality_bps social_bps "
        "submitted_on price_score_bps total_score_bps rank_no status "
        "created_by created_at"
    ),
    "civic_kpis": column_tuple(
        "id code framework_id name metric_kind target_bps floor_bps max_credit_bps "
        "status created_by created_at"
    ),
    "civic_kpi_periods": column_tuple(
        "id code kpi_id period_start period_end numerator_count denominator_count "
        "measured_bps shortfall_bps credit_bps period_charge_cents credit_cents "
        "status recorded_by recorded_on decided_by decided_on created_by created_at"
    ),
    "civic_disclosures": column_tuple(
        "id code authority_code requester_ref subject received_on due_on status "
        "total_pages released_pages redacted_pages withheld_pages release_bps "
        "decided_by decided_on refusal_ground created_by created_at"
    ),
    "civic_disclosure_items": column_tuple(
        "id disclosure_id document_code title classification pages exemption"
    ),
    "civic_budget_allocations": column_tuple(
        "id budget_year_id category share_bps allocated_cents"
    ),
    "civic_spend_entries": column_tuple(
        "id code budget_year_id framework_id category entry_kind amount_cents "
        "entry_on reference_code created_by created_at"
    ),
}
