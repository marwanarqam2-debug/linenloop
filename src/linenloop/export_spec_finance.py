"""Finance tables. Composed into the snapshot spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "gl_accounts": column_tuple("id code name kind normal_balance status created_at"),
    "gl_mappings": column_tuple("id role account_code created_at"),
    "cost_centres": column_tuple("id code name plant_id status created_at"),
    "accounting_periods": column_tuple(
        "id code starts_on ends_on status closed_by closed_at created_at"
    ),
    "close_checklist_items": column_tuple(
        "id period_id item_key label required done_by done_at note"
    ),
    "journal_entries": column_tuple(
        "id code entry_date source_kind source_code memo status reversal_of created_by "
        "posted_by posted_at created_at "
    ),
    "journal_lines": column_tuple(
        "id entry_id account_code debit_cents credit_cents cost_centre_code plant_id memo "
    ),
    "budgets": column_tuple("id code name period_start period_end status created_at"),
    "budget_lines": column_tuple("id budget_id cost_centre_code category amount_cents"),
    "fixed_assets": column_tuple(
        "id code name kind machine_id vehicle_id plant_id cost_centre_code acquired_on "
        "cost_cents residual_cents life_months method status disposed_on disposal_cents "
        "created_at "
    ),
    "depreciation_lines": column_tuple(
        "id asset_id period_code period_end amount_cents accumulated_cents "
        "book_value_cents journal_code created_at "
    ),
    "cashflow_runs": column_tuple("id code as_of horizon_weeks opening_cents actor created_at"),
    "cashflow_lines": column_tuple(
        "id run_id week_start inflow_cents outflow_cents net_cents closing_cents"
    ),
}
