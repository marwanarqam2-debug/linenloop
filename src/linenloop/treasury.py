"""Treasury: bank accounts, cash movements, positions, liquidity.

Balances are derived, never stored: an account's balance on a date
is its opening amount plus the signed movements valued on or before
that date, so a back-dated movement restates history exactly instead
of leaving a stored balance disagreeing with its own ledger. Only a
four-character account tail is stored -- enough to match a statement
line to an account, never a credential to present.

Liquidity (in :mod:`linenloop.treasury_liquidity`) ties the
existing cash-flow forecast to this position: the opening figure is
the summed USD balance, not a number typed at the prompt.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.finance2_common import require_cents, require_currency_code
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    record_status_change,
)

ACCOUNT_KINDS = ("checking", "savings", "cash", "escrow", "deposit")
ACCOUNT_STATUSES = ("active", "frozen", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("frozen", "closed"),
    "frozen": ("active", "closed"),
    "closed": (),
}
# Movement kind -> sign. Fees and payments leave; receipts, interest
# and refunds arrive. Adjustments carry their own sign in the amount,
# because a correction can point either way and guessing is worse.
MOVEMENT_SIGNS = {
    "receipt": 1,
    "interest": 1,
    "refund": 1,
    "payment": -1,
    "fee": -1,
    "tax": -1,
    "adjustment": 0,
}
_TAIL_RE = re.compile(r"^[A-Za-z0-9]{4}$")

_SELECT = "SELECT * FROM bank_accounts"


def balance_cents(db: Database, account_id: int, as_of: date) -> int:
    """Opening plus signed movements valued on or before ``as_of``."""
    row = db.query_one(
        "SELECT ba.opening_cents + COALESCE((SELECT SUM(bm.amount_cents)"
        " FROM bank_movements bm WHERE bm.account_id = ba.id AND bm.value_on <= ?), 0)"
        " AS balance FROM bank_accounts ba WHERE ba.id = ? AND ba.opened_on <= ?",
        (as_of.isoformat(), account_id, as_of.isoformat()),
    )
    return int(row["balance"]) if row else 0


def _with_position(db: Database, row: Row, as_of: date) -> Row:
    balance = balance_cents(db, int(row["id"]), as_of)
    row["as_of"] = as_of.isoformat()
    row["balance_cents"] = balance
    row["available_cents"] = balance + int(row["overdraft_limit_cents"])
    row["headroom_cents"] = balance - int(row["minimum_balance_cents"])
    row["below_minimum"] = balance < int(row["minimum_balance_cents"])
    return row


@mutation
def add_bank_account(
    db: Database,
    actor: str,
    code: str,
    name: str,
    bank_name: str,
    account_tail: str,
    kind: str,
    currency_code: str,
    opening_cents: int,
    overdraft_limit_cents: int,
    minimum_balance_cents: int,
    opened_on: str,
) -> Row:
    """Open a bank account record. Every figure is explicit: an
    opening balance or overdraft limit nobody stated is not zero by
    default, it is unknown, and unknown cash is not liquidity."""
    code = v.require_code(code)
    tail = account_tail.strip()
    if not _TAIL_RE.match(tail):
        raise ValidationError(
            "account tail must be exactly four letters/digits (never the full number)"
        )
    opening = require_cents(opening_cents, "opening balance")
    overdraft = require_cents(overdraft_limit_cents, "overdraft limit", minimum=0)
    minimum = require_cents(minimum_balance_cents, "minimum balance")
    if opening < -overdraft:
        raise ConflictError(f"opening balance {opening} is below the overdraft floor {-overdraft}")
    opened = v.parse_date(opened_on, "opened date")
    ensure_new_code(db, "bank_accounts", code, "bank account")
    cursor = db.execute(
        "INSERT INTO bank_accounts (code, name, bank_name, account_tail, kind,"
        " currency_code, opening_cents, overdraft_limit_cents,"
        " minimum_balance_cents, opened_on, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_text(bank_name, "bank name"),
            tail,
            v.require_choice(kind, ACCOUNT_KINDS, "account kind"),
            require_currency_code(currency_code),
            opening,
            overdraft,
            minimum,
            opened.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "bank_account.add",
        "bank_account",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_bank_account(db, code, opened.isoformat())


def get_bank_account(db: Database, code: str, as_of: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE code = ?", code, "bank account")
    return _with_position(db, row, v.parse_date(as_of, "as-of date"))


def list_bank_accounts(
    db: Database,
    as_of: str,
    status: str | None = None,
    currency_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    day = v.parse_date(as_of, "as-of date")
    checked = v.check_listing(limit, status, ACCOUNT_STATUSES)
    currency = require_currency_code(currency_code) if currency_code else None
    rows = list_select(db, _SELECT, "code", limit, ("status", checked), ("currency_code", currency))
    return [_with_position(db, row, day) for row in rows]


@mutation
def set_bank_account_status(db: Database, actor: str, code: str, status: str, on: str) -> Row:
    status = v.require_choice(status, ACCOUNT_STATUSES, "status")
    day = v.parse_date(on, "status date")
    row = fetch_by_code(db, _SELECT + " WHERE code = ?", code, "bank account")
    check_transition(str(row["status"]), status, _TRANSITIONS, "bank account", code)
    if status == "closed":
        balance = balance_cents(db, int(row["id"]), day)
        if balance != 0:
            raise ConflictError(
                f"bank account {code} still holds {balance} cents; move it before closing"
            )
        pending = db.query_one(
            "SELECT COUNT(*) AS n FROM bank_transfers WHERE status = 'pending'"
            " AND (from_account_id = ? OR to_account_id = ?)",
            (row["id"], row["id"]),
        )
        if pending and int(pending["n"]) > 0:
            raise ConflictError(f"bank account {code} has pending transfer(s)")
        db.execute(
            "UPDATE bank_accounts SET closed_on = ? WHERE id = ?",
            (day.isoformat(), row["id"]),
        )
    record_status_change(db, actor, "bank_accounts", "bank_account", code, row, status)
    return get_bank_account(db, code, day.isoformat())


@mutation
def record_movement(
    db: Database,
    actor: str,
    account_code: str,
    kind: str,
    amount_cents: int,
    value_on: str,
    reference: str,
) -> Row:
    """Record one signed cash movement against an active account.

    The amount is entered positive and the kind carries the sign
    (adjustments excepted); a movement that would breach the
    overdraft floor on its value date is refused, not clamped.
    """
    kind = v.require_choice(kind, tuple(MOVEMENT_SIGNS), "movement kind")
    amount = require_cents(amount_cents, "movement amount")
    if kind == "adjustment":
        if amount == 0:
            raise ValidationError("adjustment amount must not be zero")
        signed = amount
    else:
        if amount <= 0:
            raise ValidationError(f"{kind} amount must be positive; the kind carries the sign")
        signed = amount * MOVEMENT_SIGNS[kind]
    day = v.parse_date(value_on, "value date")
    account = fetch_by_code(db, _SELECT + " WHERE code = ?", account_code, "bank account")
    if account["status"] != "active":
        raise StateError(f"bank account {account_code} is {account['status']}, not active")
    if day < v.parse_date(str(account["opened_on"]), "opened date"):
        raise ValidationError(f"value date {day} is before the account opened")
    # The floor is checked on the value date and at the latest known
    # balance: a back-dated payment must not rewrite a later day into
    # breach either.
    for probe in (day, date(9999, 12, 31)):
        projected = balance_cents(db, int(account["id"]), probe) + signed
        if projected < -int(account["overdraft_limit_cents"]):
            raise ConflictError(
                f"movement would take {account_code} to {projected} cents, below"
                f" the overdraft floor {-int(account['overdraft_limit_cents'])}"
            )
    cursor = db.execute(
        "INSERT INTO bank_movements (account_id, kind, amount_cents, value_on,"
        " reference, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            account["id"],
            kind,
            signed,
            day.isoformat(),
            v.require_text(reference, "reference", 100),
            actor,
            utc_now(),
        ),
    )
    movement_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "bank_movement.record",
        "bank_movement",
        movement_id,
        {"account": account_code, "kind": kind, "amount_cents": signed},
    )
    return {
        "id": movement_id,
        "account_code": account_code,
        "kind": kind,
        "amount_cents": signed,
        "value_on": day.isoformat(),
        "balance_cents": balance_cents(db, int(account["id"]), date(9999, 12, 31)),
    }


def list_movements(
    db: Database, account_code: str, limit: int = 500, kind: str | None = None
) -> list[Row]:
    account = fetch_by_code(db, _SELECT + " WHERE code = ?", account_code, "bank account")
    allowed = (*MOVEMENT_SIGNS, "transfer_in", "transfer_out")
    checked = v.check_listing(limit, kind, allowed) if kind else None
    v.require_int(limit, "limit", 1, 10000)
    return list_select(
        db,
        "SELECT bm.*, ba.code AS account_code FROM bank_movements bm"
        " JOIN bank_accounts ba ON ba.id = bm.account_id",
        "bm.value_on, bm.id",
        limit,
        ("bm.account_id", int(account["id"])),
        ("bm.kind", checked),
    )


def cash_position(db: Database, as_of: str) -> dict[str, Any]:
    """Per-account positions with totals kept apart by currency."""
    day = v.parse_date(as_of, "as-of date")
    accounts = list_bank_accounts(db, as_of, limit=10000)
    totals: dict[str, int] = {}
    for row in accounts:
        if row["status"] == "closed":
            continue
        currency = str(row["currency_code"])
        totals[currency] = totals.get(currency, 0) + int(row["balance_cents"])
    return {
        "as_of": day.isoformat(),
        "accounts": accounts,
        "totals_by_currency_cents": dict(sorted(totals.items())),
        "below_minimum": [str(r["code"]) for r in accounts if r["below_minimum"]],
    }
