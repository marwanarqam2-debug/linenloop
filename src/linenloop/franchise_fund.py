"""Marketing fund ledger: contributions, spend, adjustments.

Contributions arrive from issued royalty statements (and reverse on
void); spend cannot overdraw the balance on its date; adjustments
are signed corrections that cannot take the fund negative. The
report reconciles contributions against issued statements' marketing
dues, so a missing or double posting is visible, not absorbed.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, ValidationError
from linenloop.franchise_common import parse_on, require_cents
from linenloop.records import ensure_new_code


def record_fund_entry(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    amount: int,
    statement_id: int | None,
    occurred_on: str,
    description: str,
) -> int:
    ensure_new_code(db, "marketing_fund_entries", code, "marketing fund entry")
    cursor = db.execute(
        "INSERT INTO marketing_fund_entries (code, kind, amount_cents, statement_id,"
        " occurred_on, description, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (code, kind, amount, statement_id, occurred_on, description, actor, utc_now()),
    )
    entry_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        f"marketing_fund.{kind}",
        "marketing_fund_entry",
        entry_id,
        {"code": code, "amount_cents": amount},
    )
    return entry_id


def fund_balance_cents(db: Database, as_of: date | None = None) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM marketing_fund_entries "
        "WHERE (? IS NULL OR occurred_on <= ?)",
        (as_of.isoformat() if as_of else None, as_of.isoformat() if as_of else None),
    )
    return int(row["total"]) if row else 0


@mutation
def spend_marketing_fund(
    db: Database, actor: str, code: str, amount_cents: int, occurred_on: str, description: str
) -> Row:
    """Spend from the fund; the balance on that date must cover it."""
    code = v.require_code(code, "fund entry code")
    amount = require_cents(amount_cents, "spend amount", minimum=1)
    day = parse_on(occurred_on, "occurred date")
    balance = fund_balance_cents(db, day)
    if amount > balance:
        raise ConflictError(
            f"marketing fund balance at {occurred_on} is {balance} cents; "
            f"spend of {amount} would overdraw it"
        )
    record_fund_entry(
        db,
        actor,
        code,
        "spend",
        -amount,
        None,
        day.isoformat(),
        v.require_text(description, "description"),
    )
    return marketing_fund_report(db, occurred_on)


@mutation
def adjust_marketing_fund(
    db: Database, actor: str, code: str, amount_cents: int, occurred_on: str, description: str
) -> Row:
    """Signed correction; the fund may not end negative because of it."""
    code = v.require_code(code, "fund entry code")
    amount = require_cents(amount_cents, "adjustment amount")
    if amount == 0:
        raise ValidationError("adjustment amount must not be zero")
    day = parse_on(occurred_on, "occurred date")
    if fund_balance_cents(db) + amount < 0:
        raise ConflictError("adjustment would overdraw the marketing fund")
    record_fund_entry(
        db,
        actor,
        code,
        "adjustment",
        amount,
        None,
        day.isoformat(),
        v.require_text(description, "description"),
    )
    return marketing_fund_report(db, occurred_on)


def marketing_fund_report(db: Database, as_of: str) -> dict[str, object]:
    day = parse_on(as_of, "as-of date")
    rows = db.query(
        "SELECT kind, COALESCE(SUM(amount_cents), 0) AS total, COUNT(*) AS n "
        "FROM marketing_fund_entries WHERE occurred_on <= ? GROUP BY kind",
        (day.isoformat(),),
    )
    by_kind = {str(r["kind"]): int(r["total"]) for r in rows}
    expected = db.query_one(
        "SELECT COALESCE(SUM(marketing_due_cents), 0) AS total FROM royalty_statements "
        "WHERE status IN ('issued', 'paid')"
    )
    entries = db.query(
        "SELECT e.*, s.code AS statement_code FROM marketing_fund_entries e "
        "LEFT JOIN royalty_statements s ON s.id = e.statement_id "
        "WHERE e.occurred_on <= ? ORDER BY e.occurred_on, e.id",
        (day.isoformat(),),
    )
    return {
        "as_of": day.isoformat(),
        "contributions_cents": by_kind.get("contribution", 0),
        "spend_cents": -by_kind.get("spend", 0),
        "adjustments_cents": by_kind.get("adjustment", 0),
        "balance_cents": sum(by_kind.values()),
        "expected_contributions_cents": int(expected["total"]) if expected else 0,
        "entries": entries,
    }
