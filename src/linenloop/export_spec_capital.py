"""Capital tables. Composed into the snapshot spec (export v57).

Parents before children so import satisfies foreign keys: policies
and insured limits, claims, factor batches and their lines,
facilities, covenants, tests and waivers, then packs with their
lines and customer concentration rows. Every column travels --
cover, settlement and covenant history are the record, and there
are no credentials in this round to exclude. Customer and invoice
references are coded strings, so these tables import without
depending on the operational records they summarise.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "capital_policies": column_tuple(
        "id code name insurer starts_on ends_on indemnity_bps excess_cents "
        "aggregate_limit_cents premium_cents status created_by created_at"
    ),
    "capital_insured_limits": column_tuple(
        "id code policy_id customer_code limit_cents approved_on expires_on "
        "status created_by created_at"
    ),
    "capital_claims": column_tuple(
        "id code policy_id limit_id customer_code invoice_code loss_cents "
        "excess_cents eligible_cents covered_cents paid_cents recovered_cents "
        "insurer_recovery_cents retained_recovery_cents status filed_on filed_by "
        "assessed_on decided_by decided_on paid_on closed_on created_by created_at"
    ),
    "capital_factor_batches": column_tuple(
        "id code factor_name recourse_kind advance_bps fee_bps gross_cents "
        "advance_cents fee_cents reserve_cents collected_cents shortfall_cents "
        "release_cents repayment_cents factor_loss_cents status funded_on funded_by "
        "settled_on settled_by created_by created_at"
    ),
    "capital_factor_lines": column_tuple(
        "id batch_id invoice_code customer_code face_cents due_on advance_cents "
        "fee_cents reserve_cents collected_cents shortfall_cents status"
    ),
    "capital_facilities": column_tuple(
        "id code name lender facility_kind limit_cents drawn_cents margin_bps "
        "starts_on matures_on status created_by created_at"
    ),
    "capital_covenants": column_tuple(
        "id code facility_id name metric_kind comparator threshold_bps status created_by created_at"
    ),
    "capital_covenant_tests": column_tuple(
        "id code covenant_id period_end numerator_cents denominator_cents ratio_bps "
        "threshold_bps comparator result headroom_bps status tested_by tested_on "
        "created_by created_at"
    ),
    "capital_waivers": column_tuple(
        "id code test_id reason requested_by requested_on expires_on status "
        "decided_by decided_on created_by created_at"
    ),
    "capital_packs": column_tuple(
        "id code name period_start period_end as_of status revenue_cents "
        "receivables_cents ageing_current_cents ageing_1_30_cents ageing_31_60_cents "
        "ageing_61_90_cents ageing_90_plus_cents top_customer_code concentration_bps "
        "customer_count covenant_pass covenant_fail covenant_waived "
        "insured_limit_cents claims_paid_cents factored_gross_cents finalised_on "
        "created_by created_at"
    ),
    "capital_pack_lines": column_tuple(
        "id pack_id line_kind customer_code invoice_code amount_cents due_on"
    ),
    "capital_pack_customers": column_tuple("id pack_id customer_code receivable_cents share_bps"),
}
