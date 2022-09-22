"""Doctor checks for the ledger, budgets, assets and periods."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def finance_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "journal_entries" in table_set:
        count_check(
            db,
            checks,
            "journal_balancing",
            "SELECT COUNT(*) AS n FROM (SELECT je.id FROM journal_entries je"
            " JOIN journal_lines jl ON jl.entry_id = je.id"
            " GROUP BY je.id HAVING SUM(jl.debit_cents) <> SUM(jl.credit_cents))",
            "every journal entry balances",
            "{n} journal entr(ies) do not balance",
        )
        count_check(
            db,
            checks,
            "journal_line_sides",
            "SELECT COUNT(*) AS n FROM journal_lines"
            " WHERE (debit_cents = 0) = (credit_cents = 0)"
            " OR debit_cents < 0 OR credit_cents < 0",
            "journal lines are single-sided and non-negative",
            "{n} journal line(s) malformed",
        )
        count_check(
            db,
            checks,
            "posted_journal_stamps",
            "SELECT COUNT(*) AS n FROM journal_entries"
            " WHERE status IN ('posted', 'reversed') AND posted_at IS NULL",
            "posted journals carry their posting stamp",
            "{n} posted journal(s) missing posting stamp",
        )
    if "fixed_assets" in table_set:
        count_check(
            db,
            checks,
            "asset_book_values",
            "SELECT COUNT(*) AS n FROM fixed_assets fa"
            " WHERE fa.residual_cents >= fa.cost_cents"
            " OR COALESCE((SELECT SUM(amount_cents) FROM depreciation_lines dl"
            "   WHERE dl.asset_id = fa.id), 0) > fa.cost_cents - fa.residual_cents",
            "asset book values stay at or above residual",
            "{n} asset(s) depreciated below residual",
        )
        count_check(
            db,
            checks,
            "depreciation_journals",
            "SELECT COUNT(*) AS n FROM depreciation_lines WHERE journal_code = ''",
            "depreciation lines name their journal",
            "{n} depreciation line(s) without a journal",
        )
    if "accounting_periods" in table_set:
        count_check(
            db,
            checks,
            "period_bounds",
            "SELECT COUNT(*) AS n FROM accounting_periods"
            " WHERE ends_on < starts_on"
            " OR (status IN ('closed', 'locked') AND closed_at IS NULL)",
            "period bounds and close stamps agree",
            "{n} period(s) inconsistent",
        )
        count_check(
            db,
            checks,
            "cashflow_arithmetic",
            "SELECT COUNT(*) AS n FROM cashflow_lines"
            " WHERE net_cents <> inflow_cents - outflow_cents",
            "cash-flow lines net correctly",
            "{n} cash-flow line(s) do not net",
        )
    return checks
