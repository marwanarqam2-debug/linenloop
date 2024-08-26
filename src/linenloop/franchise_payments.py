"""Franchise payments and arrears.

Payments name exactly one target -- a royalty statement or a
shared-service allocation -- never overpay (no invented credit
balances), and settle the target only when paid in full. Arrears are
derived from due dates at a stated as-of date, never stored.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_common import parse_on, require_cents
from linenloop.franchise_royalties import _SELECT, get_statement
from linenloop.records import ensure_new_code, fetch_by_code

PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "offset")


@mutation
def record_payment(
    db: Database,
    actor: str,
    code: str,
    target_kind: str,
    target_code: str,
    amount_cents: int,
    paid_on: str,
    method: str,
    reference: str,
) -> Row:
    """Pay a statement or shared-service allocation, exactly once over.

    Partial payments are real; overpayment is refused rather than
    parked as an invented credit balance.
    """
    code = v.require_code(code, "payment code")
    target_kind = v.require_choice(target_kind, ("statement", "allocation"), "target kind")
    amount = require_cents(amount_cents, "payment amount", minimum=1)
    paid = parse_on(paid_on, "paid date")
    method = v.require_choice(method, PAYMENT_METHODS, "payment method")
    reference = v.require_text(reference, "payment reference", 200)
    if target_kind == "statement":
        target = get_statement(db, target_code)
        table, due_field = "royalty_statements", "total_due_cents"
        if target["status"] != "issued":
            raise StateError(
                f"statement {target_code} is {target['status']}; "
                "only issued statements take payments"
            )
        if paid < date.fromisoformat(str(target["issued_on"])):
            raise ValidationError(f"paid date {paid_on} precedes issue {target['issued_on']}")
    else:
        target = fetch_by_code(
            db,
            "SELECT al.*, p.issued_on AS pool_issued_on FROM shared_service_allocations al "
            "JOIN shared_service_pools p ON p.id = al.pool_id WHERE al.code = ?",
            target_code,
            "shared-service allocation",
            "allocation code",
        )
        table, due_field = "shared_service_allocations", "amount_cents"
        if target["status"] != "issued":
            raise StateError(
                f"allocation {target_code} is {target['status']}; "
                "only issued allocations take payments"
            )
        if paid < date.fromisoformat(str(target["pool_issued_on"])):
            raise ValidationError(
                f"paid date {paid_on} precedes pool issue {target['pool_issued_on']}"
            )
    outstanding = int(target[due_field]) - int(target["paid_cents"])
    if amount > outstanding:
        raise ConflictError(
            f"payment {amount} exceeds outstanding {outstanding} on {target_kind} {target_code}"
        )
    ensure_new_code(db, "franchise_payments", code, "franchise payment")
    cursor = db.execute(
        "INSERT INTO franchise_payments (code, target_kind, statement_id, allocation_id,"
        " amount_cents, paid_on, method, reference, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            target_kind,
            int(target["id"]) if target_kind == "statement" else None,
            int(target["id"]) if target_kind == "allocation" else None,
            amount,
            paid.isoformat(),
            method,
            reference,
            actor,
            utc_now(),
        ),
    )
    new_paid = int(target["paid_cents"]) + amount
    settled = new_paid == int(target[due_field])
    db.execute(
        f"UPDATE {table} SET paid_cents = ?, status = ? WHERE id = ?",  # noqa: S608
        (new_paid, "paid" if settled else target["status"], target["id"]),
    )
    if target_kind == "allocation" and settled:
        _maybe_pool_paid(db, int(target["pool_id"]))
    db.audit(
        actor,
        "franchise_payment.record",
        "franchise_payment",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "target_kind": target_kind,
            "target": target_code,
            "amount_cents": amount,
            "settled": settled,
        },
    )
    return get_payment(db, code)


def _maybe_pool_paid(db: Database, pool_id: int) -> None:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM shared_service_allocations WHERE pool_id = ? "
        "AND status = 'issued'",
        (pool_id,),
    )
    if row and int(row["n"]) == 0:
        db.execute(
            "UPDATE shared_service_pools SET status = 'paid' WHERE id = ? AND status = 'issued'",
            (pool_id,),
        )


def get_payment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT * FROM franchise_payments WHERE code = ?",
        code,
        "franchise payment",
        "payment code",
    )


def list_payments(
    db: Database, target_kind: str | None = None, target_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    kind = (
        v.require_choice(target_kind, ("statement", "allocation"), "target kind")
        if target_kind
        else None
    )
    return db.query(
        "SELECT pay.*, s.code AS statement_code, al.code AS allocation_code "
        "FROM franchise_payments pay LEFT JOIN royalty_statements s ON s.id = pay.statement_id "
        "LEFT JOIN shared_service_allocations al ON al.id = pay.allocation_id "
        "WHERE (? IS NULL OR pay.target_kind = ?) AND (? IS NULL OR s.code = ? OR al.code = ?) "
        "ORDER BY pay.paid_on, pay.code LIMIT ?",
        (kind, kind, target_code, target_code, target_code, limit),
    )


def arrears(db: Database, as_of: str) -> dict[str, object]:
    """Issued, unpaid and past due at ``as_of``: statements + allocations."""
    day = parse_on(as_of, "as-of date")
    statements = db.query(
        _SELECT + " WHERE s.status = 'issued' AND s.paid_cents < s.total_due_cents "
        "AND s.due_on < ? ORDER BY s.due_on, s.code",
        (day.isoformat(),),
    )
    allocations = db.query(
        "SELECT al.*, p.code AS pool_code, p.due_on, a.code AS agreement_code, "
        "f.code AS franchisee_code FROM shared_service_allocations al "
        "JOIN shared_service_pools p ON p.id = al.pool_id "
        "JOIN franchise_agreements a ON a.id = al.agreement_id "
        "JOIN franchisees f ON f.id = a.franchisee_id "
        "WHERE al.status = 'issued' AND al.paid_cents < al.amount_cents AND p.due_on < ? "
        "ORDER BY p.due_on, al.code",
        (day.isoformat(),),
    )
    for row in statements:
        row["outstanding_cents"] = int(row["total_due_cents"]) - int(row["paid_cents"])
        row["days_overdue"] = (day - date.fromisoformat(str(row["due_on"]))).days
    for row in allocations:
        row["outstanding_cents"] = int(row["amount_cents"]) - int(row["paid_cents"])
        row["days_overdue"] = (day - date.fromisoformat(str(row["due_on"]))).days
    total = sum(int(r["outstanding_cents"]) for r in statements + allocations)
    return {
        "as_of": day.isoformat(),
        "statements": statements,
        "allocations": allocations,
        "arrears_count": len(statements) + len(allocations),
        "arrears_cents": total,
    }
