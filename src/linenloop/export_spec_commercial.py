"""Commercial tables. Composed into the snapshot spec by export_spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "tax_jurisdictions": column_tuple("id code name country status created_at"),
    "tax_rates": column_tuple("id jurisdiction_id rate_bps effective_from effective_to created_at"),
    "site_tax_assignments": column_tuple("id site_id jurisdiction_id effective_from created_at"),
    "price_indices": column_tuple("id code name publisher created_at"),
    "index_values": column_tuple("index_id period value_milli"),
    "contract_escalations": column_tuple(
        "contract_id index_id base_period cap_bps floor_bps last_applied_period created_at "
    ),
    "escalation_events": column_tuple(
        "id contract_id period index_change_bps applied_bps lines_changed actor created_at "
    ),
    "contract_renewals": column_tuple(
        "id code contract_id new_contract_id proposed_starts_on proposed_ends_on "
        "price_change_bps status decided_by created_at "
    ),
    "deposits": column_tuple(
        "id code customer_id contract_id amount_cents method received_on status created_at "
    ),
    "deposit_applications": column_tuple(
        "id deposit_id invoice_id amount_cents kind applied_on actor created_at"
    ),
    "statement_runs": column_tuple("id code period_start period_end status created_at"),
    "statements": column_tuple(
        "id run_id customer_id opening_cents invoiced_cents paid_cents credited_cents "
        "deposits_applied_cents closing_cents status "
    ),
    "claims": column_tuple(
        "id code customer_id incident_id delivery_id kind description claimed_cents "
        "excess_cents settled_cents insurer insurer_reference status opened_on "
        "closed_on created_at "
    ),
    "credit_assessments": column_tuple(
        "id code customer_id assessed_on score band recommended_limit_cents factors "
        "actor created_at "
    ),
}
