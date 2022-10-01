"""General ledger journal entries, posting and export.

The chart of accounts, role mappings and cost centres live in
:mod:`linenloop.gl_chart` and are re-exported here. Every entry must
balance to the cent before it can post; posting into a closed period
is refused; a posted entry is corrected by reversal, never edited.
Amounts are integer cents throughout.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from typing import Any

from linenloop import periods
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.gl_chart import (
    ACCOUNT_KINDS,
    NORMAL_BALANCES,
    ROLES,
    add_account,
    add_cost_centre,
    get_account,
    get_cost_centre,
    list_accounts,
    list_cost_centres,
    list_mappings,
    mapped_account,
    retire_account,
    set_mapping,
)
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.validation import (
    check_listing,
    optional_text,
    parse_date,
    parse_period,
    require_code,
    require_int,
    require_text,
)

__all__ = [
    "ACCOUNT_KINDS",
    "ENTRY_STATUSES",
    "NORMAL_BALANCES",
    "ROLES",
    "Line",
    "account_ledger",
    "add_account",
    "add_cost_centre",
    "create_entry",
    "delete_draft",
    "export_journal",
    "export_journal_csv",
    "get_account",
    "get_cost_centre",
    "get_entry",
    "list_accounts",
    "list_cost_centres",
    "list_entries",
    "list_mappings",
    "mapped_account",
    "post_entry",
    "retire_account",
    "reverse_entry",
    "set_mapping",
    "trial_balance",
]

ENTRY_STATUSES = ("draft", "posted", "reversed")

Line = tuple[str, int, int, str, str]  # account, debit, credit, cost centre, plant


def _validate_lines(db: Database, lines: Sequence[Line]) -> tuple[int, int]:
    if len(lines) < 2:
        raise ValidationError("a journal entry needs at least two lines")
    debits = credits = 0
    for account_code, debit, credit, centre, plant_code in lines:
        account = get_account(db, account_code)
        if account["status"] != "active":
            raise StateError(f"account {account_code} is retired")
        require_int(debit, "debit", minimum=0)
        require_int(credit, "credit", minimum=0)
        if (debit == 0) == (credit == 0):
            raise ValidationError("each line is a debit or a credit, never both or neither")
        if centre:
            get_cost_centre(db, centre)
        if plant_code:
            get_plant(db, plant_code)
        debits += debit
        credits += credit
    if debits != credits:
        raise ValidationError(f"journal does not balance: debits {debits} != credits {credits}")
    if debits == 0:
        raise ValidationError("journal entry total must be positive")
    return debits, credits


@mutation
def create_entry(
    db: Database,
    actor: str,
    code: str,
    entry_date: str,
    lines: Sequence[Line],
    memo: str = "",
    source_kind: str = "manual",
    source_code: str = "",
) -> Row:
    code = require_code(code)
    day = parse_date(entry_date, "entry date")
    ensure_new_code(db, "journal_entries", code, "journal entry")
    if source_code:
        existing = db.query_one(
            "SELECT code FROM journal_entries WHERE source_kind = ? AND source_code = ?"
            " AND status <> 'reversed'",
            (source_kind, source_code),
        )
        if existing:
            raise ConflictError(
                f"{source_kind} {source_code} already journalled as {existing['code']}"
            )
    _validate_lines(db, lines)
    cursor = db.execute(
        "INSERT INTO journal_entries (code, entry_date, source_kind, source_code, memo,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            day.isoformat(),
            require_code(source_kind, "source kind"),
            source_code,
            optional_text(memo, "memo"),
            actor,
            utc_now(),
        ),
    )
    entry_id = int(cursor.lastrowid or 0)
    for account_code, debit, credit, centre, plant_code in lines:
        plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
        db.execute(
            "INSERT INTO journal_lines (entry_id, account_code, debit_cents, credit_cents,"
            " cost_centre_code, plant_id) VALUES (?, ?, ?, ?, ?, ?)",
            (entry_id, account_code, debit, credit, centre, plant_id),
        )
    db.audit(
        actor,
        "gl.entry",
        "journal_entry",
        entry_id,
        {"code": code, "source": f"{source_kind}:{source_code}"},
    )
    return get_entry(db, code)


def get_entry(db: Database, code: str) -> Row:
    entry = fetch_by_code(db, "SELECT * FROM journal_entries WHERE code = ?", code, "journal entry")
    lines = db.query(
        "SELECT jl.account_code, jl.debit_cents, jl.credit_cents, jl.cost_centre_code,"
        " p.code AS plant_code FROM journal_lines jl"
        " LEFT JOIN plants p ON p.id = jl.plant_id WHERE jl.entry_id = ? ORDER BY jl.id",
        (entry["id"],),
    )
    entry["lines"] = lines
    entry["total_cents"] = sum(int(line["debit_cents"]) for line in lines)
    entry["balanced"] = entry["total_cents"] == sum(int(line["credit_cents"]) for line in lines)
    return entry


def list_entries(
    db: Database, status: str | None = None, source_kind: str | None = None, limit: int = 500
) -> list[Row]:
    check_listing(limit)
    rows = db.query(
        "SELECT je.*, COALESCE(SUM(jl.debit_cents), 0) AS total_cents"
        " FROM journal_entries je LEFT JOIN journal_lines jl ON jl.entry_id = je.id"
        " GROUP BY je.id ORDER BY je.entry_date, je.code LIMIT ?",
        (limit,),
    )
    if status is not None:
        rows = [row for row in rows if row["status"] == status]
    if source_kind is not None:
        rows = [row for row in rows if row["source_kind"] == source_kind]
    return rows


@mutation
def post_entry(db: Database, actor: str, code: str) -> Row:
    entry = get_entry(db, code)
    if entry["status"] != "draft":
        raise StateError(f"journal entry {code} is {entry['status']}, not draft")
    if not entry["balanced"]:
        raise StateError(f"journal entry {code} does not balance")
    periods.require_open_for_date(db, str(entry["entry_date"]), "post a journal")
    db.execute(
        "UPDATE journal_entries SET status = 'posted', posted_by = ?, posted_at = ? WHERE id = ?",
        (actor, utc_now(), entry["id"]),
    )
    db.audit(actor, "gl.post", "journal_entry", int(entry["id"]), {"code": code})
    return get_entry(db, code)


@mutation
def delete_draft(db: Database, actor: str, code: str) -> Row:
    entry = get_entry(db, code)
    if entry["status"] != "draft":
        raise StateError(f"only draft entries can be deleted; {code} is {entry['status']}")
    db.execute("DELETE FROM journal_lines WHERE entry_id = ?", (entry["id"],))
    db.execute("DELETE FROM journal_entries WHERE id = ?", (entry["id"],))
    db.audit(actor, "gl.entry_delete", "journal_entry", int(entry["id"]), {"code": code})
    return {"code": code, "deleted": True}


@mutation
def reverse_entry(
    db: Database, actor: str, code: str, reversal_code: str, entry_date: str, reason: str
) -> Row:
    entry = get_entry(db, code)
    if entry["status"] != "posted":
        raise StateError(f"only posted entries can be reversed; {code} is {entry['status']}")
    reason = require_text(reason, "reason")
    lines: list[Line] = [
        (
            str(line["account_code"]),
            int(line["credit_cents"]),
            int(line["debit_cents"]),
            str(line["cost_centre_code"]),
            str(line["plant_code"] or ""),
        )
        for line in entry["lines"]
    ]
    reversal = create_entry(
        db,
        actor,
        reversal_code,
        entry_date,
        lines,
        memo=f"reversal of {code}: {reason}",
        source_kind="reversal",
        source_code=code,
    )
    db.execute("UPDATE journal_entries SET reversal_of = ? WHERE id = ?", (code, reversal["id"]))
    post_entry(db, actor, reversal_code)
    db.execute("UPDATE journal_entries SET status = 'reversed' WHERE id = ?", (entry["id"],))
    db.audit(
        actor,
        "gl.reverse",
        "journal_entry",
        int(entry["id"]),
        {"code": code, "reversal": reversal_code, "reason": reason},
    )
    return get_entry(db, reversal_code)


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
