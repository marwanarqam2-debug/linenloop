"""Supplier invoices and the three-way match.

Paying a supplier invoice checks three documents agree: the purchase
order (what we agreed to buy, at what price), the goods receipt (what
arrived), and the invoice (what they charge). Quantity invoiced may not
exceed quantity received; unit price may drift only inside a stated
tolerance; the invoice total must equal its lines plus tax. A mismatch
disputes the invoice with every variance named -- it is never quietly
adjusted to match.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from linenloop import periods
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.purchase_orders import get_purchase_order, list_po_lines
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.suppliers import get_supplier

INVOICE_STATUSES = ("received", "matched", "disputed", "approved", "paid")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("matched", "disputed"),
    "matched": ("approved", "disputed"),
    "disputed": ("matched",),
    "approved": ("paid",),
    "paid": (),
}
_SELECT = (
    "SELECT inv.*, s.code AS supplier_code, po.code AS purchase_order_code,"
    " COALESCE((SELECT SUM(amount_cents) FROM supplier_payments pay"
    "   WHERE pay.supplier_invoice_id = inv.id), 0) AS paid_cents"
    " FROM supplier_invoices inv JOIN suppliers s ON s.id = inv.supplier_id"
    " LEFT JOIN purchase_orders po ON po.id = inv.purchase_order_id"
)


@dataclass(frozen=True)
class MatchLine:
    sku: str
    ordered_quantity: int
    received_quantity: int
    invoiced_quantity: int
    ordered_price_cents: int
    invoiced_price_cents: int


def match_variances(lines: list[MatchLine], price_tolerance_bps: int = 100) -> list[str]:
    """Every three-way variance in ``lines``; empty means matched."""
    v.require_int(price_tolerance_bps, "price tolerance bps", 0, 10000)
    variances: list[str] = []
    for line in lines:
        if line.invoiced_quantity > line.received_quantity:
            variances.append(
                f"{line.sku}: invoiced {line.invoiced_quantity} but only"
                f" {line.received_quantity} received"
            )
        if line.invoiced_quantity > line.ordered_quantity:
            variances.append(
                f"{line.sku}: invoiced {line.invoiced_quantity} exceeds"
                f" ordered {line.ordered_quantity}"
            )
        if line.ordered_price_cents > 0:
            drift_bps = (
                abs(line.invoiced_price_cents - line.ordered_price_cents)
                * 10000
                // line.ordered_price_cents
            )
            if drift_bps > price_tolerance_bps:
                variances.append(
                    f"{line.sku}: invoiced price {line.invoiced_price_cents}c drifts"
                    f" {drift_bps}bps from ordered {line.ordered_price_cents}c"
                )
        elif line.invoiced_price_cents != 0:
            variances.append(f"{line.sku}: ordered free but invoiced at a price")
    return variances


@mutation
def record_supplier_invoice(
    db: Database,
    actor: str,
    code: str,
    supplier_code: str,
    invoice_number: str,
    issued_on: str,
    lines: dict[str, tuple[int, int]],
    purchase_order_code: str | None = None,
    tax_cents: int = 0,
    amount_cents: int | None = None,
) -> Row:
    """Record an invoice; ``lines`` maps sku -> (quantity, unit price cents)."""
    code = v.require_code(code, "supplier invoice code")
    supplier = get_supplier(db, supplier_code)
    issued = v.parse_date(issued_on, "issued date")
    due = issued + timedelta(days=int(supplier["payment_terms_days"]))
    if not lines:
        raise ConflictError("a supplier invoice needs at least one line")
    order = None
    po_lines: dict[str, Row] = {}
    if purchase_order_code:
        order = get_purchase_order(db, purchase_order_code)
        if int(order["supplier_id"]) != int(supplier["id"]):
            raise ConflictError(
                f"purchase order {purchase_order_code} belongs to"
                f" {order['supplier_code']}, not {supplier_code}"
            )
        po_lines = {str(line["sku"]): line for line in list_po_lines(db, purchase_order_code)}
        unknown = sorted(set(lines) - set(po_lines))
        if unknown:
            raise ConflictError(
                f"invoice lines not on purchase order {purchase_order_code}: {', '.join(unknown)}"
            )
    computed = sum(quantity * price for quantity, price in lines.values()) + tax_cents
    v.require_int(tax_cents, "tax", 0, 100000000)
    if amount_cents is not None and amount_cents != computed:
        raise ConflictError(
            f"invoice amount {amount_cents}c does not equal lines plus tax {computed}c"
        )
    if db.query_one(
        "SELECT id FROM supplier_invoices WHERE supplier_id = ? AND invoice_number = ?",
        (supplier["id"], v.require_text(invoice_number, "invoice number", 64)),
    ):
        raise ConflictError(
            f"supplier {supplier_code} invoice {invoice_number} is already recorded"
        )
    ensure_new_code(db, "supplier_invoices", code, "supplier invoice")
    cursor = db.execute(
        "INSERT INTO supplier_invoices (code, supplier_id, purchase_order_id, invoice_number,"
        " issued_on, due_on, amount_cents, tax_cents, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            supplier["id"],
            int(order["id"]) if order else None,
            invoice_number.strip(),
            issued.isoformat(),
            due.isoformat(),
            computed,
            tax_cents,
            utc_now(),
        ),
    )
    invoice_id = int(cursor.lastrowid or 0)
    for sku, (quantity, price) in sorted(lines.items()):
        v.require_int(quantity, f"quantity {sku}", 1, 1000000)
        v.require_int(price, f"unit price {sku}", 0, 100000000)
        if sku in po_lines:
            db.execute(
                "INSERT INTO supplier_invoice_lines (invoice_id, purchase_order_line_id,"
                " quantity, unit_price_cents) VALUES (?, ?, ?, ?)",
                (invoice_id, po_lines[sku]["id"], quantity, price),
            )
    db.audit(actor, "supplier_invoice.record", "supplier_invoice", invoice_id, {"code": code})
    return get_supplier_invoice(db, code)


def get_supplier_invoice(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        f"{_SELECT} WHERE inv.code = ?",
        code,
        "supplier invoice",
        "supplier invoice code",
    )
    return {**row, "balance_cents": int(row["amount_cents"]) - int(row["paid_cents"])}


def list_supplier_invoices(
    db: Database, status: str | None = None, supplier_code: str | None = None
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, INVOICE_STATUSES, "status")
    rows = db.query(
        f"{_SELECT} WHERE (? IS NULL OR inv.status = ?) AND (? IS NULL OR s.code = ?)"
        " ORDER BY inv.due_on, inv.code",
        (status, status, supplier_code, supplier_code),
    )
    return [
        {**row, "balance_cents": int(row["amount_cents"]) - int(row["paid_cents"])} for row in rows
    ]


@mutation
def match_supplier_invoice(
    db: Database, actor: str, code: str, price_tolerance_bps: int = 100
) -> Row:
    invoice = get_supplier_invoice(db, code)
    if invoice["status"] not in ("received", "disputed", "matched"):
        raise StateError(f"supplier invoice {code} is {invoice['status']}; matching is closed")
    if not invoice["purchase_order_code"]:
        raise ConflictError(
            f"supplier invoice {code} has no purchase order; three-way match is impossible"
        )
    rows = db.query(
        "SELECT po.sku, po.quantity AS ordered_quantity,"
        " po.received_quantity, sil.quantity AS invoiced_quantity,"
        " po.unit_price_cents AS ordered_price_cents,"
        " sil.unit_price_cents AS invoiced_price_cents"
        " FROM supplier_invoice_lines sil"
        " JOIN purchase_order_lines po ON po.id = sil.purchase_order_line_id"
        " WHERE sil.invoice_id = ? ORDER BY po.sku",
        (invoice["id"],),
    )
    variances = match_variances(
        [
            MatchLine(
                sku=str(row["sku"]),
                ordered_quantity=int(row["ordered_quantity"]),
                received_quantity=int(row["received_quantity"]),
                invoiced_quantity=int(row["invoiced_quantity"]),
                ordered_price_cents=int(row["ordered_price_cents"]),
                invoiced_price_cents=int(row["invoiced_price_cents"]),
            )
            for row in rows
        ],
        price_tolerance_bps,
    )
    status = "disputed" if variances else "matched"
    detail = "; ".join(variances)
    db.execute(
        "UPDATE supplier_invoices SET status = ?, match_detail = ? WHERE id = ?",
        (status, detail, invoice["id"]),
    )
    db.audit(
        actor,
        "supplier_invoice.match",
        "supplier_invoice",
        int(invoice["id"]),
        {"status": status, "variances": len(variances)},
    )
    return get_supplier_invoice(db, code)


@mutation
def approve_supplier_invoice(db: Database, actor: str, code: str) -> Row:
    invoice = get_supplier_invoice(db, code)
    check_transition(str(invoice["status"]), "approved", _TRANSITIONS, "supplier invoice", code)
    db.execute("UPDATE supplier_invoices SET status = 'approved' WHERE id = ?", (invoice["id"],))
    db.audit(
        actor, "supplier_invoice.approve", "supplier_invoice", int(invoice["id"]), {"code": code}
    )
    return get_supplier_invoice(db, code)


@mutation
def pay_supplier_invoice(
    db: Database,
    actor: str,
    payment_code: str,
    invoice_code: str,
    amount_cents: int,
    paid_on: str,
    method: str = "bank_transfer",
    reference: str = "",
) -> Row:
    invoice = get_supplier_invoice(db, invoice_code)
    if invoice["status"] != "approved":
        raise StateError(
            f"supplier invoice {invoice_code} is {invoice['status']};"
            " only approved invoices are paid"
        )
    v.require_int(amount_cents, "payment amount", 1, 100000000)
    if amount_cents > int(invoice["balance_cents"]):
        raise ConflictError(
            f"payment {amount_cents}c exceeds the invoice balance {invoice['balance_cents']}c"
        )
    periods.require_open_for_date(
        db, v.parse_date(paid_on, "paid date").isoformat(), "record a supplier payment"
    )
    ensure_new_code(
        db, "supplier_payments", v.require_code(payment_code, "payment code"), "supplier payment"
    )
    cursor = db.execute(
        "INSERT INTO supplier_payments (code, supplier_invoice_id, amount_cents, paid_on,"
        " method, reference, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            payment_code,
            invoice["id"],
            amount_cents,
            v.parse_date(paid_on, "paid date").isoformat(),
            v.require_text(method, "method", 50),
            v.optional_text(reference, "reference", 100),
            utc_now(),
        ),
    )
    payment_id = int(cursor.lastrowid or 0)
    if amount_cents == int(invoice["balance_cents"]):
        db.execute("UPDATE supplier_invoices SET status = 'paid' WHERE id = ?", (invoice["id"],))
    db.audit(
        actor,
        "supplier_invoice.pay",
        "supplier_invoice",
        int(invoice["id"]),
        {"payment": payment_code, "amount_cents": amount_cents},
    )
    return {**get_supplier_invoice(db, invoice_code), "payment_id": payment_id}


def payables_ageing(db: Database, as_of: str) -> list[Row]:
    """Unpaid supplier balances in due-date buckets."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        f"{_SELECT} WHERE inv.status IN ('received', 'matched', 'disputed', 'approved')"
    )
    buckets = {"not_due": 0, "1_30_days": 0, "31_60_days": 0, "over_60_days": 0}
    counts = dict.fromkeys(buckets, 0)
    for row in rows:
        balance = int(row["amount_cents"]) - int(row["paid_cents"])
        if balance <= 0:
            continue
        overdue = (on - v.parse_date(str(row["due_on"]))).days
        bucket = (
            "not_due"
            if overdue <= 0
            else "1_30_days"
            if overdue <= 30
            else "31_60_days"
            if overdue <= 60
            else "over_60_days"
        )
        buckets[bucket] += balance
        counts[bucket] += 1
    return [
        {"bucket": name, "invoices": counts[name], "balance_cents": buckets[name]}
        for name in buckets
    ]
