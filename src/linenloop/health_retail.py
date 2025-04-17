"""Doctor checks for retail and consumer laundry.

Failures are broken invariants the domain enforces on write --
till sessions whose expected cash does not recompute from sales,
payments, refunds and movements; credit and points balances that
do not mirror their ledgers; order totals that do not match
lines, payments and settled cases; refund exposure beyond what
was paid; machine prices that are not whole coins. Warnings are
states an operator should clear: tills left open past their day,
closed tills carrying variance, subscriptions past period end
awaiting renewal, ready orders past promise, open chargebacks.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_EXPECTED = (
    "t.opening_float_cents"
    " + COALESCE((SELECT SUM(amount_cents) FROM retail_cycle_sales s"
    " WHERE s.till_session_id = t.id AND s.tender = 'cash'), 0)"
    " + COALESCE((SELECT SUM(amount_cents) FROM retail_order_payments p"
    " WHERE p.till_session_id = t.id AND p.tender = 'cash'), 0)"
    " - COALESCE((SELECT SUM(amount_cents) FROM retail_refunds r"
    " WHERE r.pay_till_session_id = t.id AND r.status = 'paid'"
    " AND r.pay_tender = 'cash'), 0)"
    " + COALESCE((SELECT SUM(CASE kind WHEN 'float_in' THEN amount_cents"
    " ELSE -amount_cents END) FROM retail_till_movements m"
    " WHERE m.till_session_id = t.id), 0)"
)

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "retail_till_sessions",
        "retail_till_reconciliation",
        "SELECT COUNT(*) AS n FROM retail_till_sessions t"  # noqa: S608
        " WHERE t.status = 'closed' AND (t.expected_cash_cents <> "
        + _EXPECTED
        + " OR t.variance_cents <> t.counted_cash_cents - t.expected_cash_cents)",
        "closed tills recompute expected cash and variance exactly",
        "{n} closed till(s) whose expected cash or variance does not recompute",
    ),
    fail(
        "retail_till_sessions",
        "retail_one_open_till_per_store",
        "SELECT COUNT(*) AS n FROM retail_till_sessions a"
        " JOIN retail_till_sessions b ON b.store_id = a.store_id AND b.id > a.id"
        " WHERE a.status = 'open' AND b.status = 'open'",
        "no store carries two open till sessions",
        "{n} store(s) with two open till sessions",
    ),
    fail(
        "retail_cycle_sales",
        "retail_cycle_sale_arithmetic",
        "SELECT COUNT(*) AS n FROM retail_cycle_sales s"
        " JOIN retail_machines m ON m.id = s.machine_id"
        " WHERE s.amount_cents <> s.cycles * s.unit_price_cents"
        " OR (s.tender = 'cash' AND s.coins * m.coin_value_cents <> s.amount_cents)"
        " OR (s.tender <> 'cash' AND s.coins <> 0)",
        "cycle sales price and coin counts are exact",
        "{n} cycle sale(s) whose amount or coins do not recompute",
    ),
    fail(
        "retail_machines",
        "retail_machine_coin_prices",
        "SELECT COUNT(*) AS n FROM retail_machines WHERE cycle_price_cents % coin_value_cents <> 0",
        "every machine price is a whole number of its coins",
        "{n} machine(s) priced in fractional coins",
    ),
    fail(
        "retail_members",
        "retail_loyalty_ledger_mirror",
        "SELECT COUNT(*) AS n FROM retail_members m WHERE m.points_balance < 0"
        " OR m.points_balance <> COALESCE((SELECT SUM(points)"
        " FROM retail_loyalty_ledger l WHERE l.member_id = m.id), 0)"
        " OR m.lifetime_points <> COALESCE((SELECT SUM(points)"
        " FROM retail_loyalty_ledger l WHERE l.member_id = m.id"
        " AND l.kind = 'earn'), 0)",
        "points balances and lifetime mirror the loyalty ledger",
        "{n} member(s) whose points do not mirror the ledger",
    ),
    fail(
        "retail_subscriptions",
        "retail_credit_ledger_mirror",
        "SELECT COUNT(*) AS n FROM retail_subscriptions s"
        " WHERE s.credits_balance < 0 OR s.credits_balance <> COALESCE("
        "(SELECT SUM(credits) FROM retail_credit_ledger l"
        " WHERE l.subscription_id = s.id), 0)"
        " OR (s.status = 'cancelled' AND s.credits_balance <> 0)",
        "credit balances mirror the credit ledger; cancelled hold none",
        "{n} subscription(s) whose credits do not mirror the ledger",
    ),
    fail(
        "retail_orders",
        "retail_order_totals",
        "SELECT COUNT(*) AS n FROM retail_orders o WHERE"
        " o.subtotal_cents <> COALESCE((SELECT SUM(line_total_cents)"
        " FROM retail_order_lines l WHERE l.order_id = o.id), 0)"
        " OR o.total_cents <> o.subtotal_cents - o.discount_cents + o.tax_cents"
        " OR o.paid_cents <> COALESCE((SELECT SUM(amount_cents)"
        " FROM retail_order_payments p WHERE p.order_id = o.id), 0)"
        " OR o.refunded_cents <> COALESCE((SELECT SUM(amount_cents)"
        " FROM retail_refunds r WHERE r.order_id = o.id"
        " AND r.status IN ('paid','lost')), 0)"
        " OR o.paid_cents > o.total_cents OR o.discount_cents > o.subtotal_cents",
        "order totals match lines, payments and settled cases",
        "{n} consumer order(s) whose totals do not match their records",
    ),
    fail(
        "retail_order_payments",
        "retail_credit_payment_value",
        "SELECT COUNT(*) AS n FROM retail_order_payments p"
        " JOIN retail_subscriptions s ON s.id = p.subscription_id"
        " JOIN retail_plans pl ON pl.id = s.plan_id"
        " WHERE p.tender = 'credits'"
        " AND p.amount_cents <> p.credits_used * pl.credit_value_cents",
        "credit payments are worth credits times the plan credit value",
        "{n} credit payment(s) not worth their stated credits",
    ),
    fail(
        "retail_refunds",
        "retail_refund_exposure",
        "SELECT COUNT(*) AS n FROM retail_orders o WHERE o.paid_cents <"
        " COALESCE((SELECT SUM(amount_cents) FROM retail_refunds r"
        " WHERE r.order_id = o.id"
        " AND r.status IN ('requested','approved','paid','opened','lost')), 0)",
        "refund and chargeback exposure never exceeds what was paid",
        "{n} order(s) carrying case exposure beyond payment",
    ),
    fail(
        "retail_refunds",
        "retail_refund_segregation",
        "SELECT COUNT(*) AS n FROM retail_refunds WHERE kind = 'refund'"
        " AND status IN ('approved','rejected','paid')"
        " AND decided_by = requested_by",
        "refund decisions are segregated from requests",
        "{n} refund(s) decided by their own requester",
    ),
    warn(
        "retail_till_sessions",
        "retail_till_left_open",
        "SELECT COUNT(*) AS n FROM retail_till_sessions"
        " WHERE status = 'open' AND opened_on < date('now', '-1 day')",
        "no till session left open past its day",
        "{n} till session(s) left open past their day",
    ),
    warn(
        "retail_till_sessions",
        "retail_till_variance",
        "SELECT COUNT(*) AS n FROM retail_till_sessions"
        " WHERE status = 'closed' AND variance_cents <> 0",
        "no closed till carrying a cash variance",
        "{n} closed till(s) carrying a cash variance",
    ),
    warn(
        "retail_subscriptions",
        "retail_subscription_renewal_due",
        "SELECT COUNT(*) AS n FROM retail_subscriptions"
        " WHERE status = 'active' AND period_end <= date('now')",
        "no active subscription past its period end",
        "{n} subscription(s) past period end awaiting renewal",
    ),
    warn(
        "retail_orders",
        "retail_orders_overdue_ready",
        "SELECT COUNT(*) AS n FROM retail_orders"
        " WHERE status = 'ready' AND promised_on < date('now')",
        "no ready order past its promised date",
        "{n} ready order(s) past their promised date",
    ),
    warn(
        "retail_refunds",
        "retail_chargebacks_open",
        "SELECT COUNT(*) AS n FROM retail_refunds WHERE status = 'opened'",
        "no chargeback awaiting decision",
        "{n} chargeback(s) awaiting decision",
    ),
)


def retail_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
