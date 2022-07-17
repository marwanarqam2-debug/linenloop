"""Invoice lifecycle: issue, payment, void and overdue marking.

Generation and pricing live in billing; this module owns the state
machine after a draft exists, including the credit-limit gate on
issuing and the balance guard on payments.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.billing import PAYMENT_METHODS, get_invoice, outstanding_cents
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError


@mutation
def issue_invoice(db: Database, actor: str, code: str, issued_on: str) -> Row:
    issued = v.parse_date(issued_on, "issue date")
    invoice = get_invoice(db, code)
    if invoice["status"] != "draft":
        raise StateError(f"invoice {code} is {invoice['status']}, not draft")
    if int(invoice["total_cents"]) <= 0:
        raise StateError(f"invoice {code} has no positive total to issue")
    customer = get_customer(db, str(invoice["customer_code"]))
    if customer["status"] == "closed":
        raise StateError(f"customer {invoice['customer_code']} is closed")
    credit_limit = int(customer["credit_limit_cents"])
    if credit_limit > 0:
        exposure = outstanding_cents(db, int(customer["id"])) + int(invoice["total_cents"])
        if exposure > credit_limit:
            raise ConflictError(
                f"issuing {code} would take {invoice['customer_code']} to"
                f" {exposure} cents outstanding, over the {credit_limit}"
                " cent credit limit"
            )
    due = issued + timedelta(days=int(customer["payment_terms_days"]))
    db.execute(
        "UPDATE invoices SET status = 'issued', issued_on = ?, due_on = ? WHERE id = ?",
        (issued.isoformat(), due.isoformat(), invoice["id"]),
    )
    db.audit(actor, "invoice.issue", "invoice", int(invoice["id"]), {"due_on": due.isoformat()})
    return get_invoice(db, code)


@mutation
def record_payment(
    db: Database,
    actor: str,
    code: str,
    amount_cents: int,
    method: str,
    paid_on: str,
    reference: str = "",
) -> Row:
    v.require_int(amount_cents, "payment amount", minimum=1)
    method = v.require_choice(method, PAYMENT_METHODS, "payment method")
    paid = v.parse_date(paid_on, "payment date")
    invoice = get_invoice(db, code)
    if invoice["status"] not in ("issued", "overdue"):
        raise StateError(f"invoice {code} is {invoice['status']}; payments need an issued invoice")
    if amount_cents > int(invoice["balance_cents"]):
        raise ConflictError(
            f"payment of {amount_cents} exceeds the {invoice['balance_cents']}"
            f" cent balance on {code}"
        )
    db.execute(
        "INSERT INTO payments (invoice_id, amount_cents, method, reference,"
        " paid_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            invoice["id"],
            amount_cents,
            method,
            v.optional_text(reference, "reference", 100),
            paid.isoformat(),
            utc_now(),
        ),
    )
    settled = amount_cents == int(invoice["balance_cents"])
    if settled:
        db.execute("UPDATE invoices SET status = 'paid' WHERE id = ?", (invoice["id"],))
    db.audit(
        actor,
        "invoice.payment",
        "invoice",
        int(invoice["id"]),
        {"amount_cents": amount_cents, "method": method},
    )
    return get_invoice(db, code)


@mutation
def void_invoice(db: Database, actor: str, code: str) -> Row:
    invoice = get_invoice(db, code)
    if invoice["status"] not in ("draft", "issued", "overdue"):
        raise StateError(f"invoice {code} is {invoice['status']} and cannot be voided")
    if int(invoice["paid_cents"]) > 0:
        raise ConflictError(f"invoice {code} has payments; refund before voiding")
    if int(invoice["credit_cents"]) > 0:
        raise ConflictError(f"invoice {code} has credit notes; void those first")
    db.execute("UPDATE invoices SET status = 'void' WHERE id = ?", (invoice["id"],))
    # Charges that rode on this invoice return to pending so the next
    # invoice can pick them up; voiding must not make them vanish.
    db.execute(
        "UPDATE charges SET status = 'pending', invoice_id = NULL"
        " WHERE invoice_id = ? AND status = 'invoiced'",
        (invoice["id"],),
    )
    db.audit(actor, "invoice.void", "invoice", int(invoice["id"]), {})
    return get_invoice(db, code)


@mutation
def mark_overdue(db: Database, actor: str, as_of: str) -> list[Row]:
    """Flip issued invoices past their due date to overdue; return them."""
    day = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT id, code FROM invoices"
        " WHERE status = 'issued' AND due_on IS NOT NULL AND due_on < ?"
        " ORDER BY code",
        (day.isoformat(),),
    )
    for row in rows:
        db.execute("UPDATE invoices SET status = 'overdue' WHERE id = ?", (row["id"],))
        db.audit(actor, "invoice.overdue", "invoice", int(row["id"]), {"as_of": day.isoformat()})
    return [get_invoice(db, str(row["code"])) for row in rows]
