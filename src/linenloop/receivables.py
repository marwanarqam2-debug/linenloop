"""Receivables depth: credit notes, dunning, payment allocation.

Credit notes reduce an issued invoice's balance without rewriting it --
the original document stands, the correction is its own document.
Dunning escalates overdue invoices through named levels on a schedule,
recording each step so "we chased them" is evidence, not memory.
Customer payments arrive as one amount and are allocated across open
invoices, oldest first or by explicit instruction; whatever cannot be
allocated stays as unallocated customer credit, visible until used.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import periods
from linenloop import validation as v
from linenloop.billing import PAYMENT_METHODS, get_invoice, list_invoices
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code

# (level, min days overdue, label, days until next action)
DUNNING_LEVELS = (
    (1, 1, "reminder", 7),
    (2, 8, "second notice", 14),
    (3, 22, "final notice", 23),
    (4, 46, "collections referral", 30),
)


def dunning_level(days_overdue: int) -> tuple[int, str, int] | None:
    current: tuple[int, str, int] | None = None
    for level, threshold, label, next_in in DUNNING_LEVELS:
        if days_overdue >= threshold:
            current = (level, label, next_in)
    return current


@mutation
def issue_credit_note(
    db: Database,
    actor: str,
    code: str,
    invoice_code: str,
    amount_cents: int,
    reason: str,
) -> Row:
    code = v.require_code(code)
    v.require_int(amount_cents, "credit amount", minimum=1)
    invoice = get_invoice(db, invoice_code)
    if invoice["status"] not in ("issued", "overdue"):
        raise StateError(
            f"invoice {invoice_code} is {invoice['status']}; credit notes need an issued invoice"
        )
    if amount_cents > int(invoice["balance_cents"]):
        raise ConflictError(
            f"credit of {amount_cents} exceeds the {invoice['balance_cents']}"
            f" cent balance on {invoice_code}"
        )
    ensure_new_code(db, "credit_notes", code, "credit note")
    cursor = db.execute(
        "INSERT INTO credit_notes (code, invoice_id, amount_cents, reason,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, invoice["id"], amount_cents, v.require_text(reason, "reason"), actor, utc_now()),
    )
    if amount_cents == int(invoice["balance_cents"]):
        db.execute("UPDATE invoices SET status = 'paid' WHERE id = ?", (invoice["id"],))
    db.audit(
        actor,
        "credit_note.issue",
        "credit_note",
        int(cursor.lastrowid or 0),
        {"invoice": invoice_code, "amount_cents": amount_cents},
    )
    return get_credit_note(db, code)


def get_credit_note(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT cn.*, inv.code AS invoice_code FROM credit_notes cn"
        " JOIN invoices inv ON inv.id = cn.invoice_id WHERE cn.code = ?",
        code,
        "credit note",
    )


def list_credit_notes(db: Database, invoice_code: str | None = None) -> list[Row]:
    rows = db.query(
        "SELECT cn.code FROM credit_notes cn JOIN invoices inv ON inv.id = cn.invoice_id"
        " WHERE (? IS NULL OR inv.code = ?) ORDER BY cn.code",
        (invoice_code, invoice_code),
    )
    return [get_credit_note(db, str(row["code"])) for row in rows]


@mutation
def void_credit_note(db: Database, actor: str, code: str) -> Row:
    note = get_credit_note(db, code)
    if note["status"] != "issued":
        raise StateError(f"credit note {code} is {note['status']}")
    invoice = get_invoice(db, str(note["invoice_code"]))
    db.execute("UPDATE credit_notes SET status = 'void' WHERE id = ?", (note["id"],))
    if invoice["status"] == "paid":
        db.execute("UPDATE invoices SET status = 'issued' WHERE id = ?", (invoice["id"],))
    db.audit(actor, "credit_note.void", "credit_note", int(note["id"]), {})
    return get_credit_note(db, code)


@mutation
def run_dunning(db: Database, actor: str, as_of: str) -> list[Row]:
    """Escalate every overdue invoice whose level has risen; return events."""
    day = v.parse_date(as_of, "as-of date")
    events: list[Row] = []
    for invoice in list_invoices(db, status="overdue"):
        if not invoice["due_on"] or int(invoice["balance_cents"]) <= 0:
            continue
        days = (day - v.parse_date(str(invoice["due_on"]), "due date")).days
        level = dunning_level(days)
        if level is None:
            continue
        last = db.query_one(
            "SELECT MAX(level) AS level FROM dunning_events WHERE invoice_id = ?",
            (invoice["id"],),
        )
        if last and last["level"] is not None and int(last["level"]) >= level[0]:
            continue
        next_action = day + timedelta(days=level[2])
        cursor = db.execute(
            "INSERT INTO dunning_events (invoice_id, level, as_of, days_overdue,"
            " balance_cents, next_action_on, actor, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                invoice["id"],
                level[0],
                day.isoformat(),
                days,
                int(invoice["balance_cents"]),
                next_action.isoformat(),
                actor,
                utc_now(),
            ),
        )
        db.audit(
            actor,
            "invoice.dunning",
            "invoice",
            int(invoice["id"]),
            {"level": level[0], "label": level[1]},
        )
        events.append(
            {
                "id": int(cursor.lastrowid or 0),
                "invoice_code": invoice["code"],
                "customer_code": invoice["customer_code"],
                "level": level[0],
                "label": level[1],
                "days_overdue": days,
                "balance_cents": int(invoice["balance_cents"]),
                "next_action_on": next_action.isoformat(),
            }
        )
    return events


def dunning_history(db: Database, invoice_code: str) -> list[Row]:
    invoice = get_invoice(db, invoice_code)
    return db.query(
        "SELECT * FROM dunning_events WHERE invoice_id = ? ORDER BY level",
        (invoice["id"],),
    )


def get_customer_payment(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT cp.*, cu.code AS customer_code FROM customer_payments cp"
        " JOIN customers cu ON cu.id = cp.customer_id WHERE cp.code = ?",
        code,
        "customer payment",
    )
    allocated = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM payment_allocations"
        " WHERE customer_payment_id = ?",
        (row["id"],),
    )
    row["allocated_cents"] = int(allocated["total"]) if allocated else 0
    row["unallocated_cents"] = int(row["amount_cents"]) - row["allocated_cents"]
    row["allocations"] = db.query(
        "SELECT inv.code AS invoice_code, pa.amount_cents FROM payment_allocations pa"
        " JOIN invoices inv ON inv.id = pa.invoice_id"
        " WHERE pa.customer_payment_id = ? ORDER BY inv.code",
        (row["id"],),
    )
    return row


@mutation
def record_customer_payment(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    amount_cents: int,
    method: str,
    paid_on: str,
    reference: str = "",
    allocations: dict[str, int] | None = None,
) -> Row:
    """Record one customer payment and allocate it across open invoices.

    Without explicit ``allocations`` the oldest due invoice is settled
    first. Explicit allocations must name this customer's open invoices
    and may not exceed either the payment or an invoice balance. Any
    remainder stays unallocated -- customer credit, not a rounding error.
    """
    code = v.require_code(code)
    v.require_int(amount_cents, "payment amount", minimum=1)
    method = v.require_choice(method, PAYMENT_METHODS, "payment method")
    paid = v.parse_date(paid_on, "payment date")
    periods.require_open_for_date(db, paid.isoformat(), "record a customer payment")
    customer = get_customer(db, customer_code)
    ensure_new_code(db, "customer_payments", code, "customer payment")
    open_invoices = [
        invoice
        for invoice in list_invoices(db, customer_code=customer_code)
        if invoice["status"] in ("issued", "overdue") and int(invoice["balance_cents"]) > 0
    ]
    open_invoices.sort(key=lambda inv: (str(inv["due_on"] or "9999"), str(inv["code"])))
    plan: list[tuple[Row, int]] = []
    if allocations is not None:
        by_code = {str(inv["code"]): inv for inv in open_invoices}
        total = 0
        for invoice_code, amount in sorted(allocations.items()):
            v.require_int(amount, f"allocation for {invoice_code}", minimum=1)
            invoice = by_code.get(invoice_code)
            if invoice is None:
                raise ValidationError(
                    f"invoice {invoice_code} is not an open invoice for {customer_code}"
                )
            if amount > int(invoice["balance_cents"]):
                raise ConflictError(
                    f"allocation of {amount} exceeds the {invoice['balance_cents']}"
                    f" cent balance on {invoice_code}"
                )
            total += amount
            plan.append((invoice, amount))
        if total > amount_cents:
            raise ConflictError(
                f"allocations total {total} cents, over the {amount_cents} cent payment"
            )
    else:
        remaining = amount_cents
        for invoice in open_invoices:
            if remaining <= 0:
                break
            take = min(remaining, int(invoice["balance_cents"]))
            plan.append((invoice, take))
            remaining -= take
    cursor = db.execute(
        "INSERT INTO customer_payments (code, customer_id, amount_cents, method,"
        " reference, paid_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            amount_cents,
            method,
            v.optional_text(reference, "reference", 100),
            paid.isoformat(),
            utc_now(),
        ),
    )
    payment_id = int(cursor.lastrowid or 0)
    for invoice, amount in plan:
        db.execute(
            "INSERT INTO payment_allocations (customer_payment_id, invoice_id, amount_cents)"
            " VALUES (?, ?, ?)",
            (payment_id, invoice["id"], amount),
        )
        db.execute(
            "INSERT INTO payments (invoice_id, amount_cents, method, reference,"
            " paid_on, created_at, customer_payment_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                invoice["id"],
                amount,
                method,
                reference,
                paid.isoformat(),
                utc_now(),
                payment_id,
            ),
        )
        if amount == int(invoice["balance_cents"]):
            db.execute("UPDATE invoices SET status = 'paid' WHERE id = ?", (invoice["id"],))
    db.audit(
        actor,
        "customer_payment.record",
        "customer_payment",
        payment_id,
        {"amount_cents": amount_cents, "allocated": sum(amount for _inv, amount in plan)},
    )
    return get_customer_payment(db, code)


def customer_credit_cents(db: Database, customer_code: str) -> int:
    customer = get_customer(db, customer_code)
    row = db.query_one(
        "SELECT COALESCE(SUM(cp.amount_cents - COALESCE(pa.allocated, 0)), 0) AS credit"
        " FROM customer_payments cp"
        " LEFT JOIN (SELECT customer_payment_id, SUM(amount_cents) AS allocated"
        "            FROM payment_allocations GROUP BY customer_payment_id) pa"
        " ON pa.customer_payment_id = cp.id WHERE cp.customer_id = ?",
        (customer["id"],),
    )
    return int(row["credit"]) if row else 0


def receivables_summary(db: Database, as_of: str) -> dict[str, Any]:
    """Aged receivables: current, 1-30, 31-60, 61-90, over 90 days."""
    day = v.parse_date(as_of, "as-of date")
    buckets = {"current": 0, "1_30": 0, "31_60": 0, "61_90": 0, "over_90": 0}
    customers: dict[str, int] = {}
    for invoice in list_invoices(db):
        if invoice["status"] not in ("issued", "overdue"):
            continue
        balance = int(invoice["balance_cents"])
        if balance <= 0:
            continue
        due = invoice["due_on"]
        days = (day - v.parse_date(str(due), "due date")).days if due else 0
        if days <= 0:
            buckets["current"] += balance
        elif days <= 30:
            buckets["1_30"] += balance
        elif days <= 60:
            buckets["31_60"] += balance
        elif days <= 90:
            buckets["61_90"] += balance
        else:
            buckets["over_90"] += balance
        code = str(invoice["customer_code"])
        customers[code] = customers.get(code, 0) + balance
    return {
        "as_of": day.isoformat(),
        "buckets_cents": buckets,
        "total_cents": sum(buckets.values()),
        "by_customer_cents": dict(sorted(customers.items())),
    }
