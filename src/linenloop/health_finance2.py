"""Doctor checks for finance II: treasury, FX, settlements, revenue.

Failures are broken invariants the domain enforces on write --
transfer pairs that do not net to zero, prepared amounts whose
subtotal and tax do not make the total, settlement batches whose
counts do not add up, schedule lines that do not sum to their
schedule. Warnings are states an operator should clear: accounts
below their stated minimum, open settlement exceptions, broken
promises awaiting a decision, dunning items never sent.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "bank_accounts",
        "bank_account_tails",
        "SELECT COUNT(*) AS n FROM bank_accounts WHERE length(account_tail) != 4",
        "bank accounts store only a four-character tail",
        "{n} bank account(s) store more than a tail",
    ),
    fail(
        "bank_transfers",
        "bank_transfer_pairs",
        "SELECT COUNT(*) AS n FROM bank_transfers bt WHERE bt.status IN ('executed', "
        "'reversed') AND COALESCE((SELECT SUM(amount_cents) FROM bank_movements bm WHERE "
        "bm.transfer_id = bt.id), 0) != 0",
        "every executed transfer's movements net to zero",
        "{n} transfer(s) whose movements do not net to zero",
    ),
    fail(
        "bank_movements",
        "bank_movement_orphans",
        "SELECT COUNT(*) AS n FROM bank_movements bm WHERE bm.transfer_id IS NOT NULL AND "
        "NOT EXISTS (SELECT 1 FROM bank_transfers bt WHERE bt.id = bm.transfer_id)",
        "transfer movements name a real transfer",
        "{n} movement(s) name a missing transfer",
    ),
    warn(
        "bank_accounts",
        "bank_accounts_below_minimum",
        "SELECT COUNT(*) AS n FROM bank_accounts ba WHERE ba.status = 'active' AND "
        "ba.opening_cents + COALESCE((SELECT SUM(amount_cents) FROM bank_movements bm WHERE "
        "bm.account_id = ba.id), 0) < ba.minimum_balance_cents",
        "no active account is below its stated minimum",
        "{n} account(s) below their stated minimum balance",
    ),
    fail(
        "fx_rates",
        "fx_rate_shape",
        "SELECT COUNT(*) AS n FROM fx_rates WHERE rate_numerator <= 0 OR rate_denominator <= "
        "0 OR source = ''",
        "every FX rate is a positive fraction with a source",
        "{n} FX rate(s) malformed or unsourced",
    ),
    fail(
        "invoice_fx_amounts",
        "invoice_fx_identity",
        "SELECT COUNT(*) AS n FROM invoice_fx_amounts WHERE foreign_subtotal_minor + "
        "foreign_tax_minor != foreign_total_minor",
        "prepared subtotal plus tax equals the prepared total",
        "{n} prepared invoice(s) do not add up in their currency",
    ),
    fail(
        "settlement_batches",
        "settlement_batch_counts",
        "SELECT COUNT(*) AS n FROM settlement_batches WHERE rows_ok + rows_failed != "
        "rows_total OR gross_cents - fee_cents != net_cents",
        "settlement batch counts and totals add up",
        "{n} settlement batch(es) do not add up",
    ),
    fail(
        "settlement_lines",
        "settlement_line_arithmetic",
        "SELECT COUNT(*) AS n FROM settlement_lines WHERE gross_cents - fee_cents != "
        "net_cents OR gross_cents <= 0",
        "settlement lines net correctly",
        "{n} settlement line(s) do not net",
    ),
    fail(
        "settlement_lines",
        "settlement_double_match",
        "SELECT COUNT(*) AS n FROM (SELECT customer_payment_id FROM settlement_lines WHERE "
        "status = 'matched' AND customer_payment_id IS NOT NULL GROUP BY customer_payment_id "
        "HAVING COUNT(*) > 1)",
        "no payment is settled by two lines",
        "{n} payment(s) settled more than once",
    ),
    warn(
        "settlement_exceptions",
        "settlement_exceptions_open",
        "SELECT COUNT(*) AS n FROM settlement_exceptions WHERE status = 'open'",
        "no open settlement exceptions",
        "{n} open settlement exception(s) awaiting a decision",
    ),
    fail(
        "dunning_policy_steps",
        "dunning_step_thresholds",
        "SELECT COUNT(*) AS n FROM dunning_policy_steps a JOIN dunning_policy_steps b ON "
        "b.policy_id = a.policy_id AND b.step_no = a.step_no + 1 WHERE b.min_days_overdue <= "
        "a.min_days_overdue",
        "dunning step thresholds strictly increase",
        "{n} dunning step(s) out of threshold order",
    ),
    warn(
        "dunning_run_items",
        "dunning_items_unsent",
        "SELECT COUNT(*) AS n FROM dunning_run_items WHERE status = 'pending'",
        "no dunning items awaiting sending",
        "{n} dunning item(s) created but not sent",
    ),
    warn(
        "payment_promises",
        "promises_broken",
        "SELECT COUNT(*) AS n FROM payment_promises WHERE status = 'broken'",
        "no broken promises on record",
        "{n} broken promise(s) on record",
    ),
    fail(
        "payment_promises",
        "promises_multiple_active",
        "SELECT COUNT(*) AS n FROM (SELECT invoice_id FROM payment_promises WHERE status = "
        "'active' GROUP BY invoice_id HAVING COUNT(*) > 1)",
        "at most one active promise per invoice",
        "{n} invoice(s) with multiple active promises",
    ),
    fail(
        "revenue_schedules",
        "revenue_schedule_sums",
        "SELECT COUNT(*) AS n FROM revenue_schedules rs WHERE rs.status <> 'cancelled' AND "
        "COALESCE((SELECT SUM(amount_cents) FROM revenue_schedule_lines rl WHERE "
        "rl.schedule_id = rs.id AND rl.status <> 'cancelled'), 0) != rs.total_cents",
        "schedule lines sum to their schedule totals",
        "{n} revenue schedule(s) whose lines do not sum to the total",
    ),
    fail(
        "revenue_recognition_entries",
        "revenue_entry_chain",
        "SELECT COUNT(*) AS n FROM revenue_recognition_entries WHERE deferred_before_cents - "
        "amount_cents != deferred_after_cents OR deferred_after_cents < 0",
        "recognition entries chain deferred balances exactly",
        "{n} recognition entr(ies) break the deferred chain",
    ),
)


def finance2_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
