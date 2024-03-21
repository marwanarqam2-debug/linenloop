"""Internal bank transfers: pending, executed, cancelled, reversed.

A transfer is two movements or it is nothing: execution writes the
outgoing and incoming movement in the caller's transaction, so the
pair can never half-land. Reversal writes the mirror pair rather
than deleting history -- the original movements stand, the reversal
is its own evidence, exactly like a credit note against an invoice.
Transfers move an amount between accounts of the *same* currency;
cross-currency conversion is FX preparation, not a transfer, and
inventing a rate here would move the USD ledger by stealth.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.finance2_common import require_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.treasury import balance_cents

TRANSFER_STATUSES = ("pending", "executed", "cancelled", "reversed")
_SELECT = (
    "SELECT bt.*, fa.code AS from_account_code, ta.code AS to_account_code,"
    " fa.currency_code AS currency_code FROM bank_transfers bt"
    " JOIN bank_accounts fa ON fa.id = bt.from_account_id"
    " JOIN bank_accounts ta ON ta.id = bt.to_account_id"
)


def _account(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM bank_accounts WHERE code = ?", code, "bank account")


def get_transfer(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE bt.code = ?", code, "bank transfer")
    row["movements"] = db.query(
        "SELECT bm.id, ba.code AS account_code, bm.kind, bm.amount_cents, bm.value_on"
        " FROM bank_movements bm JOIN bank_accounts ba ON ba.id = bm.account_id"
        " WHERE bm.transfer_id = ? ORDER BY bm.id",
        (row["id"],),
    )
    return row


def list_transfers(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    checked = v.check_listing(limit, status, TRANSFER_STATUSES)
    return list_select(db, _SELECT, "bt.value_on, bt.code", limit, ("bt.status", checked))


@mutation
def create_transfer(
    db: Database,
    actor: str,
    code: str,
    from_account_code: str,
    to_account_code: str,
    amount_cents: int,
    value_on: str,
    reference: str,
) -> Row:
    code = v.require_code(code)
    amount = require_cents(amount_cents, "transfer amount", minimum=1)
    day = v.parse_date(value_on, "value date")
    if from_account_code == to_account_code:
        raise ValidationError("a transfer needs two different accounts")
    source = _account(db, from_account_code)
    target = _account(db, to_account_code)
    if source["currency_code"] != target["currency_code"]:
        raise ConflictError(
            f"accounts are {source['currency_code']} and {target['currency_code']};"
            " a transfer does not convert currency"
        )
    for account in (source, target):
        if account["status"] == "closed":
            raise StateError(f"bank account {account['code']} is closed")
        if day < v.parse_date(str(account["opened_on"]), "opened date"):
            raise ValidationError(f"value date {day} is before {account['code']} opened")
    ensure_new_code(db, "bank_transfers", code, "bank transfer")
    cursor = db.execute(
        "INSERT INTO bank_transfers (code, from_account_id, to_account_id,"
        " amount_cents, value_on, reference, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            source["id"],
            target["id"],
            amount,
            day.isoformat(),
            v.require_text(reference, "reference", 100),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "bank_transfer.create",
        "bank_transfer",
        int(cursor.lastrowid or 0),
        {"code": code, "amount_cents": amount},
    )
    return get_transfer(db, code)


def _write_pair(db: Database, actor: str, transfer: Row, on: str, sign: int) -> None:
    amount = int(transfer["amount_cents"]) * sign
    for account_id, signed in (
        (int(transfer["from_account_id"]), -amount),
        (int(transfer["to_account_id"]), amount),
    ):
        kind = "transfer_out" if signed < 0 else "transfer_in"
        db.execute(
            "INSERT INTO bank_movements (account_id, kind, amount_cents, value_on,"
            " reference, transfer_id, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                account_id,
                kind,
                signed,
                on,
                str(transfer["reference"]),
                transfer["id"],
                actor,
                utc_now(),
            ),
        )


def _check_floor(db: Database, account: Row, delta: int, on: date) -> None:
    projected = balance_cents(db, int(account["id"]), date(9999, 12, 31)) + delta
    if projected < -int(account["overdraft_limit_cents"]):
        raise ConflictError(
            f"transfer would take {account['code']} to {projected} cents on {on},"
            f" below the overdraft floor {-int(account['overdraft_limit_cents'])}"
        )


@mutation
def execute_transfer(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "execution date")
    transfer = get_transfer(db, code)
    if transfer["status"] != "pending":
        raise StateError(f"bank transfer {code} is {transfer['status']}, not pending")
    if day < v.parse_date(str(transfer["value_on"]), "value date"):
        raise ValidationError(
            f"execution date {day} is before the value date {transfer['value_on']}"
        )
    source = _account(db, str(transfer["from_account_code"]))
    target = _account(db, str(transfer["to_account_code"]))
    for account in (source, target):
        if account["status"] != "active":
            raise StateError(f"bank account {account['code']} is {account['status']}")
    _check_floor(db, source, -int(transfer["amount_cents"]), day)
    _write_pair(db, actor, transfer, day.isoformat(), 1)
    db.execute(
        "UPDATE bank_transfers SET status = 'executed', executed_on = ? WHERE id = ?",
        (day.isoformat(), transfer["id"]),
    )
    db.audit(
        actor,
        "bank_transfer.execute",
        "bank_transfer",
        int(transfer["id"]),
        {"code": code},
    )
    return get_transfer(db, code)


@mutation
def cancel_transfer(db: Database, actor: str, code: str, reason: str) -> Row:
    transfer = get_transfer(db, code)
    if transfer["status"] != "pending":
        raise StateError(f"bank transfer {code} is {transfer['status']}, not pending")
    v.require_text(reason, "reason")
    db.execute("UPDATE bank_transfers SET status = 'cancelled' WHERE id = ?", (transfer["id"],))
    db.audit(
        actor,
        "bank_transfer.cancel",
        "bank_transfer",
        int(transfer["id"]),
        {"code": code, "reason": reason},
    )
    return get_transfer(db, code)


@mutation
def reverse_transfer(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    day = v.parse_date(on, "reversal date")
    v.require_text(reason, "reason")
    transfer = get_transfer(db, code)
    if transfer["status"] != "executed":
        raise StateError(f"bank transfer {code} is {transfer['status']}, not executed")
    if day < v.parse_date(str(transfer["executed_on"]), "execution date"):
        raise ValidationError("reversal date is before the execution date")
    target = _account(db, str(transfer["to_account_code"]))
    if target["status"] != "active":
        raise StateError(f"bank account {target['code']} is {target['status']}")
    _check_floor(db, target, -int(transfer["amount_cents"]), day)
    _write_pair(db, actor, transfer, day.isoformat(), -1)
    db.execute(
        "UPDATE bank_transfers SET status = 'reversed', reversed_on = ? WHERE id = ?",
        (day.isoformat(), transfer["id"]),
    )
    db.audit(
        actor,
        "bank_transfer.reverse",
        "bank_transfer",
        int(transfer["id"]),
        {"code": code, "reason": reason},
    )
    return get_transfer(db, code)
