"""Finance-II tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys. Bank
accounts export only their four-character tail (that is all that is
ever stored) and settlement batches their source basename and hash,
so a snapshot carries no credential and no operator path.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "bank_accounts": column_tuple(
        "id code name bank_name account_tail kind currency_code opening_cents "
        "overdraft_limit_cents minimum_balance_cents opened_on status created_by "
        "created_at closed_on "
    ),
    "bank_movements": column_tuple(
        "id account_id kind amount_cents value_on reference transfer_id actor created_at "
    ),
    "bank_transfers": column_tuple(
        "id code from_account_id to_account_id amount_cents value_on reference status "
        "executed_on reversed_on actor created_at "
    ),
    "currencies": column_tuple("id code name minor_exponent symbol status created_by created_at"),
    "fx_rates": column_tuple(
        "id currency_code effective_on rate_numerator rate_denominator rate_text source "
        "actor created_at "
    ),
    "invoice_fx_amounts": column_tuple(
        "id invoice_id currency_code minor_exponent rate_numerator rate_denominator "
        "rate_text rate_effective_on as_of usd_subtotal_cents usd_tax_cents "
        "usd_total_cents usd_balance_cents foreign_subtotal_minor foreign_tax_minor "
        "foreign_total_minor foreign_balance_minor actor created_at "
    ),
    "payment_gateways": column_tuple(
        "id code name fee_bps fee_tolerance_cents status created_by created_at"
    ),
    "settlement_batches": column_tuple(
        "id code gateway_id source_name source_sha256 source_format status rows_total "
        "rows_ok rows_failed gross_cents fee_cents net_cents actor created_at "
    ),
    "settlement_lines": column_tuple(
        "id batch_id row_number settlement_ref payment_ref invoice_code gross_cents "
        "fee_cents net_cents currency_code settled_on status customer_payment_id "
        "matched_by matched_at "
    ),
    "settlement_exceptions": column_tuple(
        "id batch_id line_id row_number kind detail status resolution resolved_by "
        "resolved_at created_at "
    ),
    "dunning_policies": column_tuple("id code name status created_by created_at"),
    "dunning_policy_steps": column_tuple(
        "id policy_id step_no min_days_overdue action wait_days fee_cents"
    ),
    "dunning_runs": column_tuple(
        "id code policy_id as_of items_created items_skipped actor created_at"
    ),
    "dunning_run_items": column_tuple(
        "id run_id invoice_id step_no action days_overdue balance_cents fee_cents "
        "next_action_on status sent_on "
    ),
    "payment_promises": column_tuple(
        "id code invoice_id amount_cents balance_at_promise_cents promised_on "
        "grace_days channel contact status override_reason evaluated_on broken_on "
        "cancel_reason actor created_at "
    ),
    "revenue_schedules": column_tuple(
        "id code customer_id invoice_id description total_cents starts_on ends_on "
        "method status actor created_at "
    ),
    "revenue_schedule_lines": column_tuple(
        "id schedule_id period_start period_end days amount_cents status"
    ),
    "revenue_recognition_entries": column_tuple(
        "id code schedule_id line_id amount_cents recognized_on deferred_before_cents "
        "deferred_after_cents status reversal_reason actor created_at "
    ),
}
