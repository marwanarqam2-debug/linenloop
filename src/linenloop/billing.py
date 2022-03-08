"""Invoicing and payments, in USD cents.

An invoice is generated from what was actually delivered in a period
(delivery-line actuals priced at the contract-line rental rate, falling
back to the catalogue price), plus any manual lines such as loss or damage
charges. Contract minimum charges top the subtotal up when deliveries were
light. Tax is computed once on the subtotal. Issuing checks the customer's
credit limit against everything still outstanding.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop.customers import get_customer
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.money import tax_cents
from linenloop.pricing import PricingResolver
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_code,
    require_int,
    require_text,
)

INVOICE_STATUSES = ("draft", "issued", "paid", "overdue", "void")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "direct_debit", "other")


def _recompute(db: Database, invoice_id: int, tax_rate_bps: int) -> None:
    row = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS subtotal FROM invoice_lines WHERE invoice_id = ?",
        (invoice_id,),
    )
    subtotal = int(row["subtotal"]) if row else 0
    tax = tax_cents(subtotal, tax_rate_bps)
    db.execute(
        "UPDATE invoices SET subtotal_cents = ?, tax_cents = ?, total_cents = ? WHERE id = ?",
        (subtotal, tax, subtotal + tax, invoice_id),
    )


def generate_invoice(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    period_start: str,
    period_end: str,
    tax_rate_bps: int = 0,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code)
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    require_int(tax_rate_bps, "tax rate basis points", 0, 10000)
    with db.write():
        customer = get_customer(db, customer_code)
        if db.query_one("SELECT id FROM invoices WHERE code = ?", (code,)):
            raise ConflictError(f"invoice code already exists: {code}")
        deliveries = db.query(
            "SELECT c.id AS contract_id, i.id AS item_id, i.code AS item_code,"
            " i.name AS item_name, dl.quantity_actual AS quantity,"
            " d.scheduled_on AS scheduled_on"
            " FROM delivery_lines dl"
            " JOIN deliveries d ON d.id = dl.delivery_id"
            " JOIN contracts c ON c.id = d.contract_id"
            " JOIN items i ON i.id = dl.item_id"
            " WHERE c.customer_id = ? AND dl.kind = 'deliver'"
            "   AND d.status = 'delivered'"
            "   AND d.scheduled_on BETWEEN ? AND ?"
            "   AND COALESCE(dl.quantity_actual, 0) > 0"
            " ORDER BY i.code, d.scheduled_on",
            (customer["id"], start.isoformat(), end.isoformat()),
        )
        # Price each delivery on its own date and quantity: rate-card
        # tiers and effective dates make period-level aggregation wrong.
        # Lines then group by item and unit price for a readable invoice.
        resolver = PricingResolver.from_db(db)
        grouped: dict[tuple[int, int, str], dict[str, Any]] = {}
        for line in deliveries:
            quote = resolver.resolve(
                int(line["contract_id"]),
                int(line["item_id"]),
                parse_date(str(line["scheduled_on"])),
                int(line["quantity"]),
            )
            key = (int(line["item_id"]), quote.cents, quote.card_code or "")
            entry = grouped.setdefault(
                key,
                {
                    "item_id": line["item_id"],
                    "item_code": line["item_code"],
                    "item_name": line["item_name"],
                    "quantity": 0,
                    "unit_cents": quote.cents,
                    "card_code": quote.card_code,
                },
            )
            entry["quantity"] = int(entry["quantity"]) + int(line["quantity"])
        usage = [
            grouped[key]
            for key in sorted(grouped, key=lambda k: (str(grouped[k]["item_code"]), k[1]))
        ]
        cursor = db.execute(
            "INSERT INTO invoices (code, customer_id, period_start, period_end, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (code, customer["id"], start.isoformat(), end.isoformat(), utc_now()),
        )
        invoice_id = int(cursor.lastrowid or 0)
        subtotal = 0
        for line in usage:
            amount = int(line["quantity"]) * int(line["unit_cents"])
            subtotal += amount
            db.execute(
                "INSERT INTO invoice_lines (invoice_id, item_id, description,"
                " quantity, unit_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    invoice_id,
                    line["item_id"],
                    f"Rental {line['item_code']} {line['item_name']}"
                    + (f" ({line['card_code']})" if line["card_code"] else ""),
                    line["quantity"],
                    line["unit_cents"],
                    amount,
                ),
            )
        minimum = db.query_one(
            "SELECT COALESCE(SUM(minimum_charge_cents), 0) AS total FROM contracts"
            " WHERE customer_id = ? AND status = 'active'",
            (customer["id"],),
        )
        minimum_total = int(minimum["total"]) if minimum else 0
        if subtotal < minimum_total:
            db.execute(
                "INSERT INTO invoice_lines (invoice_id, item_id, description,"
                " quantity, unit_cents, amount_cents) VALUES (?, NULL, ?, 1, ?, ?)",
                (
                    invoice_id,
                    "Contract minimum charge adjustment",
                    minimum_total - subtotal,
                    minimum_total - subtotal,
                ),
            )
        # Pending loss/damage charges incurred in the period ride on this
        # invoice. They are added after the minimum-charge adjustment:
        # charges are not rental revenue and must not satisfy a minimum.
        pending = db.query(
            "SELECT ch.id, ch.code, ch.kind, ch.quantity, ch.unit_cents,"
            " ch.amount_cents, ch.item_id, i.code AS item_code FROM charges ch"
            " JOIN items i ON i.id = ch.item_id"
            " WHERE ch.customer_id = ? AND ch.status = 'pending'"
            " AND ch.incurred_on BETWEEN ? AND ? ORDER BY ch.incurred_on, ch.code",
            (customer["id"], start.isoformat(), end.isoformat()),
        )
        for charge in pending:
            db.execute(
                "INSERT INTO invoice_lines (invoice_id, item_id, description,"
                " quantity, unit_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    invoice_id,
                    charge["item_id"],
                    f"{str(charge['kind']).capitalize()} charge {charge['code']}"
                    f" {charge['item_code']}",
                    charge["quantity"],
                    charge["unit_cents"],
                    charge["amount_cents"],
                ),
            )
            db.execute(
                "UPDATE charges SET status = 'invoiced', invoice_id = ? WHERE id = ?",
                (invoice_id, charge["id"]),
            )
        _recompute(db, invoice_id, tax_rate_bps)
        db.audit(
            actor,
            "invoice.generate",
            "invoice",
            invoice_id,
            {"code": code, "customer": customer_code, "charges": len(pending)},
        )
    return get_invoice(db, code)


def get_invoice(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT inv.*, cu.code AS customer_code,"
        " COALESCE((SELECT SUM(amount_cents) FROM payments p"
        "           WHERE p.invoice_id = inv.id), 0) AS paid_cents"
        " FROM invoices inv JOIN customers cu ON cu.id = inv.customer_id"
        " WHERE inv.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"no such invoice: {code}")
    row["balance_cents"] = int(row["total_cents"]) - int(row["paid_cents"])
    return row


def list_invoices(
    db: Database, customer_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT inv.*, cu.code AS customer_code,"
        " COALESCE((SELECT SUM(amount_cents) FROM payments p"
        "           WHERE p.invoice_id = inv.id), 0) AS paid_cents"
        " FROM invoices inv JOIN customers cu ON cu.id = inv.customer_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR inv.status = ?)"
        " ORDER BY inv.code LIMIT ?",
        (customer_code, customer_code, status, status, limit),
    )
    for row in rows:
        row["balance_cents"] = int(row["total_cents"]) - int(row["paid_cents"])
    return rows


def list_invoice_lines(db: Database, code: str) -> list[Row]:
    invoice = get_invoice(db, code)
    return db.query(
        "SELECT il.*, i.code AS item_code FROM invoice_lines il"
        " LEFT JOIN items i ON i.id = il.item_id"
        " WHERE il.invoice_id = ? ORDER BY il.id",
        (invoice["id"],),
    )


def add_invoice_line(
    db: Database,
    actor: str,
    code: str,
    description: str,
    quantity: int,
    unit_cents: int,
    item_code: str | None = None,
    tax_rate_bps: int = 0,
) -> Row:
    """Add a manual line (loss, damage, delivery fee) to a draft invoice."""
    actor = require_actor(actor)
    require_int(quantity, "quantity", 1, 1000000)
    require_int(unit_cents, "unit price", minimum=0)
    with db.write():
        invoice = get_invoice(db, code)
        if invoice["status"] != "draft":
            raise StateError(f"invoice {code} is {invoice['status']}; lines need a draft")
        item_id = int(get_item(db, item_code)["id"]) if item_code else None
        db.execute(
            "INSERT INTO invoice_lines (invoice_id, item_id, description,"
            " quantity, unit_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                invoice["id"],
                item_id,
                require_text(description, "description"),
                quantity,
                unit_cents,
                quantity * unit_cents,
            ),
        )
        _recompute(db, int(invoice["id"]), tax_rate_bps)
        db.audit(actor, "invoice.line", "invoice", int(invoice["id"]), {"description": description})
    return get_invoice(db, code)


def outstanding_cents(db: Database, customer_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(inv.total_cents - COALESCE(p.paid, 0)), 0) AS total"
        " FROM invoices inv"
        " LEFT JOIN (SELECT invoice_id, SUM(amount_cents) AS paid"
        "            FROM payments GROUP BY invoice_id) p ON p.invoice_id = inv.id"
        " WHERE inv.customer_id = ? AND inv.status IN ('issued', 'overdue')",
        (customer_id,),
    )
    return int(row["total"]) if row else 0


def issue_invoice(db: Database, actor: str, code: str, issued_on: str) -> Row:
    actor = require_actor(actor)
    issued = parse_date(issued_on, "issue date")
    with db.write():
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


def record_payment(
    db: Database,
    actor: str,
    code: str,
    amount_cents: int,
    method: str,
    paid_on: str,
    reference: str = "",
) -> Row:
    actor = require_actor(actor)
    require_int(amount_cents, "payment amount", minimum=1)
    method = require_choice(method, PAYMENT_METHODS, "payment method")
    paid = parse_date(paid_on, "payment date")
    with db.write():
        invoice = get_invoice(db, code)
        if invoice["status"] not in ("issued", "overdue"):
            raise StateError(
                f"invoice {code} is {invoice['status']}; payments need an issued invoice"
            )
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
                optional_text(reference, "reference", 100),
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


def void_invoice(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        invoice = get_invoice(db, code)
        if invoice["status"] not in ("draft", "issued", "overdue"):
            raise StateError(f"invoice {code} is {invoice['status']} and cannot be voided")
        if int(invoice["paid_cents"]) > 0:
            raise ConflictError(f"invoice {code} has payments; refund before voiding")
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


def mark_overdue(db: Database, actor: str, as_of: str) -> list[Row]:
    """Flip issued invoices past their due date to overdue; return them."""
    actor = require_actor(actor)
    day = parse_date(as_of, "as-of date")
    with db.write():
        rows = db.query(
            "SELECT id, code FROM invoices"
            " WHERE status = 'issued' AND due_on IS NOT NULL AND due_on < ?"
            " ORDER BY code",
            (day.isoformat(),),
        )
        for row in rows:
            db.execute("UPDATE invoices SET status = 'overdue' WHERE id = ?", (row["id"],))
            db.audit(
                actor, "invoice.overdue", "invoice", int(row["id"]), {"as_of": day.isoformat()}
            )
    return [get_invoice(db, str(row["code"])) for row in rows]
