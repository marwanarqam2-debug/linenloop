"""Retail and consumer tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: stores,
machines, till sessions and movements, members and their loyalty
ledger, cycle sales, plans, subscriptions and the credit ledger,
orders with lines and payments, and refunds last because a paid
cash refund names the till it left from. Ledgers travel with the
snapshot, so a restored database still reconciles tills, credits
and points exactly.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "retail_stores": column_tuple("id code name address tax_bps status created_by created_at"),
    "retail_machines": column_tuple(
        "id code store_id kind capacity_grams cycle_price_cents "
        "cycle_minutes coin_value_cents status created_by created_at"
    ),
    "retail_till_sessions": column_tuple(
        "id code store_id opened_on opening_float_cents status "
        "counted_cash_cents expected_cash_cents variance_cents "
        "variance_reason closed_on closed_by created_by created_at"
    ),
    "retail_till_movements": column_tuple(
        "id till_session_id kind amount_cents on_date reference reason actor created_at"
    ),
    "retail_members": column_tuple(
        "id code name email phone status points_balance lifetime_points created_by created_at"
    ),
    "retail_loyalty_ledger": column_tuple(
        "id member_id kind points balance_after on_date reference reason actor created_at"
    ),
    "retail_cycle_sales": column_tuple(
        "id machine_id till_session_id member_id cycles unit_price_cents "
        "amount_cents coins tender on_date reference actor created_at"
    ),
    "retail_plans": column_tuple(
        "id code name price_cents period_days credits_per_period "
        "rollover_cap_credits credit_value_cents status created_by created_at"
    ),
    "retail_subscriptions": column_tuple(
        "id code member_id plan_id store_id status started_on period_start "
        "period_end price_cents credits_balance renewals created_by "
        "created_at cancelled_reason"
    ),
    "retail_credit_ledger": column_tuple(
        "id subscription_id kind credits balance_after on_date reference reason actor created_at"
    ),
    "retail_orders": column_tuple(
        "id code member_id store_id kind status placed_on promised_on "
        "subtotal_cents discount_cents tax_bps tax_cents total_cents "
        "paid_cents refunded_cents points_burned points_earned "
        "credits_used created_by created_at cancelled_reason"
    ),
    "retail_order_lines": column_tuple(
        "id order_id service description qty weight_grams unit_cents line_total_cents"
    ),
    "retail_order_payments": column_tuple(
        "id order_id till_session_id subscription_id tender amount_cents "
        "credits_used on_date reference actor created_at"
    ),
    "retail_refunds": column_tuple(
        "id code order_id kind status amount_cents fee_cents "
        "points_clawed_back reason requested_by requested_on decided_by "
        "decided_on pay_tender pay_till_session_id paid_on reference "
        "created_by created_at"
    ),
}
