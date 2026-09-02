"""General ledger reporting: trial balance, account ledger, export.

Split from :mod:`linenloop.gl` (entries and posting) at the seam
between writing the journal and reading it back; ``gl``
re-exports these names beside the chart, so callers keep one
ledger surface. Amounts are integer cents; exports reconcile to
the trial balance by construction, not by a second calculation.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from linenloop.db import Database, Row
from linenloop.gl_chart import get_account
from linenloop.validation import parse_date, parse_period


def trial_balance(db: Database, as_of: str) -> list[Row]:
    """Posted debit/credit totals per account up to ``as_of``."""
    day = parse_date(as_of, "as of")
    return db.query(
        "SELECT a.code, a.name, a.kind, a.normal_balance,"
        " COALESCE(SUM(jl.debit_cents), 0) AS debit_cents,"
        " COALESCE(SUM(jl.credit_cents), 0) AS credit_cents,"
        " COALESCE(SUM(jl.debit_cents - jl.credit_cents), 0) AS balance_cents"
        " FROM gl_accounts a"
        " LEFT JOIN (SELECT jl2.* FROM journal_lines jl2"
        "   JOIN journal_entries je ON je.id = jl2.entry_id"
        "   WHERE je.status IN ('posted', 'reversed') AND je.entry_date <= ?) jl"
        "   ON jl.account_code = a.code"
        " GROUP BY a.code ORDER BY a.code",
        (day.isoformat(),),
    )


def account_ledger(
    db: Database, account_code: str, period_start: str, period_end: str
) -> list[Row]:
    get_account(db, account_code)
    start, end = parse_period(period_start, period_end)
    return db.query(
        "SELECT je.entry_date, je.code AS entry_code, je.memo, je.source_kind,"
        " je.source_code, jl.debit_cents, jl.credit_cents, jl.cost_centre_code"
        " FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id"
        " WHERE jl.account_code = ? AND je.status IN ('posted', 'reversed')"
        " AND je.entry_date BETWEEN ? AND ? ORDER BY je.entry_date, je.code, jl.id",
        (account_code, start.isoformat(), end.isoformat()),
    )


def export_journal(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Posted journal lines for a period, with balancing totals."""
    start, end = parse_period(period_start, period_end)
    rows = db.query(
        "SELECT je.entry_date, je.code AS entry_code, je.source_kind, je.source_code,"
        " je.memo, jl.account_code, jl.debit_cents, jl.credit_cents,"
        " jl.cost_centre_code, p.code AS plant_code"
        " FROM journal_lines jl JOIN journal_entries je ON je.id = jl.entry_id"
        " LEFT JOIN plants p ON p.id = jl.plant_id"
        " WHERE je.status IN ('posted', 'reversed')"
        " AND je.entry_date BETWEEN ? AND ?"
        " ORDER BY je.entry_date, je.code, jl.id",
        (start.isoformat(), end.isoformat()),
    )
    debits = sum(int(row["debit_cents"]) for row in rows)
    credits = sum(int(row["credit_cents"]) for row in rows)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "lines": rows,
        "debit_cents": debits,
        "credit_cents": credits,
        "balanced": debits == credits,
    }


def export_journal_csv(db: Database, period_start: str, period_end: str) -> str:
    """The journal export as CSV text for the external ledger import."""
    export = export_journal(db, period_start, period_end)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(
        [
            "entry_date",
            "entry_code",
            "source_kind",
            "source_code",
            "memo",
            "account_code",
            "debit_cents",
            "credit_cents",
            "cost_centre_code",
            "plant_code",
        ]
    )
    for row in export["lines"]:
        writer.writerow(
            [
                row["entry_date"],
                row["entry_code"],
                row["source_kind"],
                row["source_code"],
                row["memo"],
                row["account_code"],
                row["debit_cents"],
                row["credit_cents"],
                row["cost_centre_code"],
                row["plant_code"] or "",
            ]
        )
    return buffer.getvalue()
