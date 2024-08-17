"""Franchise tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: franchisees
and agreements first, then grants/assignments/statements, the fund
entries that reference statements, pools before their allocations,
payments after both payment targets, audits before findings, and
opening projects before their checklist items. No secrets are stored
in this round -- registration references and payment references are
operator references, exported as recorded.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "franchisees": column_tuple(
        "id code name legal_name entity_kind contact_email registration_ref "
        "status created_by created_at"
    ),
    "franchise_agreements": column_tuple(
        "id code franchisee_id predecessor_id status starts_on ends_on signed_on "
        "royalty_bps marketing_bps minimum_royalty_cents revenue_base "
        "initial_fee_cents renewal_term_months notice_days cure_days "
        "transfer_fee_bps terminated_on termination_kind termination_reason "
        "created_by created_at"
    ),
    "franchise_territory_grants": column_tuple(
        "id code agreement_id territory_id exclusivity starts_on ends_on status "
        "ended_on end_reason created_by created_at"
    ),
    "franchise_plant_assignments": column_tuple(
        "id code agreement_id plant_id starts_on ends_on status ended_on "
        "end_reason created_by created_at"
    ),
    "royalty_statements": column_tuple(
        "id code agreement_id period_start period_end gross_cents "
        "tax_collected_cents refunds_cents discounts_cents base_cents revenue_base "
        "royalty_bps computed_royalty_cents minimum_cents minimum_prorated_cents "
        "covered_days days_in_month royalty_due_cents marketing_bps "
        "marketing_due_cents total_due_cents paid_cents status issued_on due_on "
        "source_ref void_reason created_by created_at"
    ),
    "marketing_fund_entries": column_tuple(
        "id code kind amount_cents statement_id occurred_on description actor created_at"
    ),
    "shared_service_pools": column_tuple(
        "id code name kind period_start period_end total_cents allocation_key "
        "status issued_on due_on void_reason created_by created_at"
    ),
    "shared_service_allocations": column_tuple(
        "id code pool_id agreement_id weight_units amount_cents paid_cents status"
    ),
    "franchise_payments": column_tuple(
        "id code target_kind statement_id allocation_id amount_cents paid_on "
        "method reference actor created_at"
    ),
    "franchise_audits": column_tuple(
        "id code agreement_id kind scheduled_on auditor status completed_on "
        "score_bps outcome cancel_reason created_by created_at"
    ),
    "franchise_audit_findings": column_tuple(
        "id code audit_id severity description raised_on cure_days due_on status "
        "cured_on evidence_ref waive_reason created_by created_at"
    ),
    "franchise_transfers": column_tuple(
        "id code agreement_id from_franchisee_id to_franchisee_id proposed_on "
        "effective_on price_cents transfer_fee_bps fee_cents status decided_by "
        "decided_on decision_reason completed_on created_by created_at"
    ),
    "franchise_opening_projects": column_tuple(
        "id code franchisee_id agreement_id territory_id plant_id site_name "
        "target_open_on status launched_on abandon_reason created_by created_at"
    ),
    "franchise_opening_items": column_tuple(
        "id project_id item_key label required status due_on completed_on evidence_ref waive_reason"
    ),
}
