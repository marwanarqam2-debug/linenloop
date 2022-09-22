"""Deposits and bonds: money held against a customer's obligations.

A deposit is a liability, not revenue: it sits held until applied to an
invoice (recorded as a payment by the ``deposit`` method so balances
reconcile), refunded, or forfeited against loss charges with a second
person agreeing. Held, applied, refunded and forfeited always sum back
to the amount received -- the doctor checks that identity.
"""

from __future__ import annotations

from linenloop import periods
from linenloop import validation as v
from linenloop.billing import get_invoice, record_payment
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code, optional_where

DEPOSIT_STATUSES = ("held", "partly_applied", "exhausted", "refunded", "forfeited")
DEPOSIT_METHODS = ("bank", "card", "cash", "bond", "guarantee")

_SELECT = (
    "SELECT d.*, cu.code AS customer_code, c.code AS contract_code,"
    " COALESCE((SELECT SUM(amount_cents) FROM deposit_applications a"
    "  WHERE a.deposit_id = d.id AND a.kind = 'applied'), 0) AS applied_cents,"
    " COALESCE((SELECT SUM(amount_cents) FROM deposit_applications a"
    "  WHERE a.deposit_id = d.id AND a.kind = 'refunded'), 0) AS refunded_cents,"
    " COALESCE((SELECT SUM(amount_cents) FROM deposit_applications a"
    "  WHERE a.deposit_id = d.id AND a.kind = 'forfeited'), 0) AS forfeited_cents"
    " FROM deposits d JOIN customers cu ON cu.id = d.customer_id"
    " LEFT JOIN contracts c ON c.id = d.contract_id"
)


def _with_held(row: Row) -> Row:
    row["held_cents"] = int(row["amount_cents"]) - (
        int(row["applied_cents"]) + int(row["refunded_cents"]) + int(row["forfeited_cents"])
    )
    return row


@mutation
def receive_deposit(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    amount_cents: int,
    received_on: str,
    contract_code: str | None = None,
    method: str = "bank",
) -> Row:
    code = v.require_code(code, "deposit code")
    ensure_new_code(db, "deposits", code, "deposit code")
    customer = get_customer(db, customer_code)
    contract_id = None
    if contract_code:
        contract = get_contract(db, contract_code)
        if int(contract["customer_id"]) != int(customer["id"]):
            raise ConflictError(
                f"contract {contract_code} belongs to {contract['customer_code']},"
                f" not {customer_code}"
            )
        contract_id = int(contract["id"])
    v.require_int(amount_cents, "deposit amount", 1, 100000000)
    method = v.require_choice(method, DEPOSIT_METHODS, "deposit method")
    received = v.parse_date(received_on, "received date")
    periods.require_open_for_date(db, received.isoformat(), "receive a deposit")
    cursor = db.execute(
        "INSERT INTO deposits (code, customer_id, contract_id, amount_cents, method,"
        " received_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, customer["id"], contract_id, amount_cents, method, received.isoformat(), utc_now()),
    )
    db.audit(
        actor,
        "deposit.receive",
        "deposit",
        cursor.lastrowid,
        {"customer": customer_code, "amount_cents": amount_cents},
    )
    return get_deposit(db, code)


def get_deposit(db: Database, code: str) -> Row:
    return _with_held(
        fetch_by_code(db, _SELECT + " WHERE d.code = ?", code, "deposit", "deposit code")
    )


def list_deposits(
    db: Database, customer_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, DEPOSIT_STATUSES)
    where, params = optional_where(("cu.code", customer_code), ("d.status", status))
    rows = db.query(
        f"{_SELECT}{where} ORDER BY d.received_on, d.code LIMIT ?",
        (*params, limit),
    )
    return [_with_held(row) for row in rows]


def _refresh_status(db: Database, deposit: Row) -> Row:
    held = int(deposit["held_cents"])
    if held > 0:
        status = "partly_applied" if held < int(deposit["amount_cents"]) else "held"
    elif int(deposit["refunded_cents"]) == int(deposit["amount_cents"]):
        status = "refunded"
    elif int(deposit["forfeited_cents"]) == int(deposit["amount_cents"]):
        status = "forfeited"
    else:
        status = "exhausted"
    db.execute("UPDATE deposits SET status = ? WHERE id = ?", (status, deposit["id"]))
    return get_deposit(db, str(deposit["code"]))


def _draw(
    db: Database,
    actor: str,
    deposit: Row,
    amount_cents: int,
    kind: str,
    on: str,
    invoice_id: int | None = None,
) -> Row:
    v.require_int(amount_cents, "amount", 1, 100000000)
    if amount_cents > int(deposit["held_cents"]):
        raise ConflictError(
            f"deposit {deposit['code']} holds {deposit['held_cents']} cents;"
            f" cannot {kind} {amount_cents}"
        )
    day = v.parse_date(on, "date")
    db.execute(
        "INSERT INTO deposit_applications (deposit_id, invoice_id, amount_cents, kind,"
        " applied_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (deposit["id"], invoice_id, amount_cents, kind, day.isoformat(), actor, utc_now()),
    )
    return _refresh_status(db, get_deposit(db, str(deposit["code"])))


@mutation
def apply_deposit(
    db: Database, actor: str, code: str, invoice_code: str, amount_cents: int, applied_on: str
) -> Row:
    deposit = get_deposit(db, code)
    invoice = get_invoice(db, invoice_code)
    if str(invoice["customer_code"]) != str(deposit["customer_code"]):
        raise ConflictError(
            f"invoice {invoice_code} belongs to {invoice['customer_code']},"
            f" deposit {code} to {deposit['customer_code']}"
        )
    # Payment first: it validates status and balance, and the deposit
    # draw then cannot fail on money already taken.
    record_payment(
        db, actor, invoice_code, amount_cents, "deposit", applied_on, reference=f"deposit {code}"
    )
    updated = _draw(
        db, actor, deposit, amount_cents, "applied", applied_on, invoice_id=int(invoice["id"])
    )
    db.audit(
        actor,
        "deposit.apply",
        "deposit",
        int(deposit["id"]),
        {"invoice": invoice_code, "amount_cents": amount_cents},
    )
    return updated


@mutation
def refund_deposit(db: Database, actor: str, code: str, amount_cents: int, refunded_on: str) -> Row:
    deposit = get_deposit(db, code)
    updated = _draw(db, actor, deposit, amount_cents, "refunded", refunded_on)
    db.audit(actor, "deposit.refund", "deposit", int(deposit["id"]), {"amount_cents": amount_cents})
    return updated


@mutation
def forfeit_deposit(
    db: Database,
    actor: str,
    code: str,
    amount_cents: int,
    forfeited_on: str,
    approved_by: str,
) -> Row:
    """Forfeiture needs a second person: it converts held money to ours."""
    if approved_by == actor:
        raise StateError("deposit forfeiture must be approved by a second person")
    deposit = get_deposit(db, code)
    updated = _draw(db, actor, deposit, amount_cents, "forfeited", forfeited_on)
    db.audit(
        actor,
        "deposit.forfeit",
        "deposit",
        int(deposit["id"]),
        {"amount_cents": amount_cents, "approved_by": approved_by},
    )
    return updated


def deposit_position(db: Database, customer_code: str | None = None) -> list[Row]:
    """Held liability per customer, for the balance sheet."""
    where, params = optional_where(("cu.code", customer_code))
    return db.query(
        "SELECT cu.code AS customer_code, COUNT(*) AS deposits,"  # noqa: S608
        " SUM(d.amount_cents) AS received_cents,"
        " SUM(d.amount_cents) - COALESCE(SUM(a.amount_cents), 0) AS held_cents"
        " FROM deposits d JOIN customers cu ON cu.id = d.customer_id"
        " LEFT JOIN (SELECT deposit_id, SUM(amount_cents) AS amount_cents"
        "            FROM deposit_applications GROUP BY deposit_id) a"
        f"  ON a.deposit_id = d.id{where} GROUP BY cu.code ORDER BY cu.code",
        params,
    )
