"""General ledger: chart of accounts, role mappings, journal entries.

Operational events become journals through role mappings (the
``accounts_receivable`` role points at whatever account the finance
team uses), so no account number is hard-coded in the domain. Every
entry must balance to the cent before it can post; posting into a
closed period is refused; a posted entry is corrected by reversal,
never edited. Amounts are integer cents throughout.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from typing import Any

from linenloop import periods
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.validation import (
    check_listing,
    optional_text,
    parse_date,
    parse_period,
    require_choice,
    require_code,
    require_int,
    require_text,
)

ACCOUNT_KINDS = ("asset", "liability", "equity", "revenue", "expense")
NORMAL_BALANCES = ("debit", "credit")
ROLES = (
    "accounts_receivable",
    "revenue",
    "tax_payable",
    "cash",
    "sales_returns",
    "accounts_payable",
    "purchases",
    "input_tax",
    "deposits_held",
    "depreciation_expense",
    "accumulated_depreciation",
    "asset_disposal",
    "fixed_assets",
)
ENTRY_STATUSES = ("draft", "posted", "reversed")
_DEFAULT_NORMAL = {
    "asset": "debit",
    "expense": "debit",
    "liability": "credit",
    "equity": "credit",
    "revenue": "credit",
}


@mutation
def add_account(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    normal_balance: str | None = None,
) -> Row:
    code = require_code(code)
    kind = require_choice(kind, ACCOUNT_KINDS, "account kind")
    normal = require_choice(
        normal_balance or _DEFAULT_NORMAL[kind], NORMAL_BALANCES, "normal balance"
    )
    ensure_new_code(db, "gl_accounts", code, "account")
    cursor = db.execute(
        "INSERT INTO gl_accounts (code, name, kind, normal_balance, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (code, require_text(name, "name"), kind, normal, utc_now()),
    )
    db.audit(
        actor, "gl.account", "gl_account", int(cursor.lastrowid or 0), {"code": code, "kind": kind}
    )
    return get_account(db, code)


def get_account(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM gl_accounts WHERE code = ?", code, "account")


def list_accounts(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    check_listing(limit)
    rows = db.query("SELECT * FROM gl_accounts ORDER BY code LIMIT ?", (limit,))
    if kind is not None:
        rows = [row for row in rows if row["kind"] == kind]
    if status is not None:
        rows = [row for row in rows if row["status"] == status]
    return rows


@mutation
def retire_account(db: Database, actor: str, code: str) -> Row:
    account = get_account(db, code)
    if account["status"] == "retired":
        raise StateError(f"account {code} is already retired")
    mapped = db.query_one("SELECT role FROM gl_mappings WHERE account_code = ?", (code,))
    if mapped:
        raise StateError(f"account {code} is mapped to role {mapped['role']}; remap first")
    db.execute("UPDATE gl_accounts SET status = 'retired' WHERE id = ?", (account["id"],))
    db.audit(actor, "gl.account_retire", "gl_account", int(account["id"]), {"code": code})
    return get_account(db, code)


@mutation
def set_mapping(db: Database, actor: str, role: str, account_code: str) -> Row:
    role = require_choice(role, ROLES, "mapping role")
    account = get_account(db, account_code)
    if account["status"] != "active":
        raise StateError(f"account {account_code} is retired")
    db.execute(
        "INSERT INTO gl_mappings (role, account_code, created_at) VALUES (?, ?, ?)"
        " ON CONFLICT(role) DO UPDATE SET account_code = excluded.account_code",
        (role, account_code, utc_now()),
    )
    db.audit(
        actor,
        "gl.mapping",
        "gl_account",
        int(account["id"]),
        {"role": role, "account": account_code},
    )
    return {"role": role, "account_code": account_code}


def list_mappings(db: Database) -> list[Row]:
    rows = db.query("SELECT role, account_code FROM gl_mappings ORDER BY role")
    mapped = {str(row["role"]) for row in rows}
    rows.extend({"role": role, "account_code": ""} for role in ROLES if role not in mapped)
    return sorted(rows, key=lambda row: str(row["role"]))


def mapped_account(db: Database, role: str) -> str:
    row = db.query_one("SELECT account_code FROM gl_mappings WHERE role = ?", (role,))
    if row is None:
        raise StateError(f"no GL account mapped for role {role}; set the mapping first")
    return str(row["account_code"])


@mutation
def add_cost_centre(
    db: Database, actor: str, code: str, name: str, plant_code: str | None = None
) -> Row:
    code = require_code(code)
    ensure_new_code(db, "cost_centres", code, "cost centre")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    cursor = db.execute(
        "INSERT INTO cost_centres (code, name, plant_id, created_at) VALUES (?, ?, ?, ?)",
        (code, require_text(name, "name"), plant_id, utc_now()),
    )
    db.audit(
        actor,
        "gl.cost_centre",
        "cost_centre",
        int(cursor.lastrowid or 0),
        {"code": code, "plant": plant_code or ""},
    )
    return get_cost_centre(db, code)


def get_cost_centre(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT cc.*, p.code AS plant_code FROM cost_centres cc"
        " LEFT JOIN plants p ON p.id = cc.plant_id WHERE cc.code = ?",
        code,
        "cost centre",
    )


def list_cost_centres(db: Database, plant_code: str | None = None) -> list[Row]:
    rows = db.query(
        "SELECT cc.*, p.code AS plant_code FROM cost_centres cc"
        " LEFT JOIN plants p ON p.id = cc.plant_id ORDER BY cc.code"
    )
    if plant_code is not None:
        rows = [row for row in rows if row["plant_code"] == plant_code]
    return rows


# --- journal entries --------------------------------------------------------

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
