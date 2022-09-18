"""Journal generation from operational events.

Each generator turns one operational record into one balanced draft
entry through the role mappings, dated when the event happened:
invoices debit receivables and credit revenue plus tax; payments
debit cash; credit notes debit sales returns; supplier invoices
debit purchases (and input tax where charged) and credit payables;
deposits debit cash and credit the deposits-held liability. Source
identity is stored on the entry, so regeneration is refused rather
than duplicated, and a bulk run reports what it created and what it
skipped because it was already journalled.
"""

from __future__ import annotations

from typing import Any

from linenloop import gl
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import fetch_by_code
from linenloop.validation import parse_period


def _line(db: Database, role: str, debit: int = 0, credit: int = 0) -> gl.Line:
    return (gl.mapped_account(db, role), debit, credit, "", "")


def _entry_code(prefix: str, source_code: str) -> str:
    return f"JE-{prefix}-{source_code}"


def _already(db: Database, source_kind: str, source_code: str) -> bool:
    return (
        db.query_one(
            "SELECT id FROM journal_entries WHERE source_kind = ? AND source_code = ?"
            " AND status <> 'reversed'",
            (source_kind, source_code),
        )
        is not None
    )


@mutation
def journal_invoice(db: Database, actor: str, invoice_code: str) -> Row:
    invoice = fetch_by_code(
        db,
        "SELECT i.*, c.code AS customer_code FROM invoices i"
        " JOIN customers c ON c.id = i.customer_id WHERE i.code = ?",
        invoice_code,
        "invoice",
    )
    if invoice["status"] not in ("issued", "overdue", "paid"):
        raise StateError(
            f"invoice {invoice_code} is {invoice['status']}; only issued invoices are journalled"
        )
    lines = [
        _line(db, "accounts_receivable", debit=int(invoice["total_cents"])),
        _line(db, "revenue", credit=int(invoice["subtotal_cents"])),
    ]
    if int(invoice["tax_cents"]):
        lines.append(_line(db, "tax_payable", credit=int(invoice["tax_cents"])))
    return gl.create_entry(
        db,
        actor,
        _entry_code("INV", invoice_code),
        str(invoice["issued_on"]),
        lines,
        memo=f"invoice {invoice_code} for {invoice['customer_code']}",
        source_kind="invoice",
        source_code=invoice_code,
    )


@mutation
def journal_credit_note(db: Database, actor: str, credit_note_code: str) -> Row:
    note = fetch_by_code(
        db,
        "SELECT cn.*, i.code AS invoice_code FROM credit_notes cn"
        " JOIN invoices i ON i.id = cn.invoice_id WHERE cn.code = ?",
        credit_note_code,
        "credit note",
    )
    if note["status"] != "issued":
        raise StateError(f"credit note {credit_note_code} is {note['status']}")
    amount = int(note["amount_cents"])
    lines = [
        _line(db, "sales_returns", debit=amount),
        _line(db, "accounts_receivable", credit=amount),
    ]
    return gl.create_entry(
        db,
        actor,
        _entry_code("CN", credit_note_code),
        str(note["created_at"])[:10],
        lines,
        memo=f"credit note {credit_note_code} on {note['invoice_code']}",
        source_kind="credit_note",
        source_code=credit_note_code,
    )


@mutation
def journal_customer_payment(db: Database, actor: str, payment_code: str) -> Row:
    payment = fetch_by_code(
        db,
        "SELECT cp.*, c.code AS customer_code FROM customer_payments cp"
        " JOIN customers c ON c.id = cp.customer_id WHERE cp.code = ?",
        payment_code,
        "customer payment",
    )
    amount = int(payment["amount_cents"])
    lines = [_line(db, "cash", debit=amount), _line(db, "accounts_receivable", credit=amount)]
    return gl.create_entry(
        db,
        actor,
        _entry_code("PAY", payment_code),
        str(payment["paid_on"]),
        lines,
        memo=f"payment {payment_code} from {payment['customer_code']}",
        source_kind="customer_payment",
        source_code=payment_code,
    )


@mutation
def journal_supplier_invoice(
    db: Database, actor: str, invoice_code: str, cost_centre_code: str = ""
) -> Row:
    invoice = fetch_by_code(
        db,
        "SELECT si.*, s.code AS supplier_code FROM supplier_invoices si"
        " JOIN suppliers s ON s.id = si.supplier_id WHERE si.code = ?",
        invoice_code,
        "supplier invoice",
    )
    if invoice["status"] not in ("approved", "paid"):
        raise StateError(
            f"supplier invoice {invoice_code} is {invoice['status']};"
            " only approved invoices are journalled"
        )
    amount, tax = int(invoice["amount_cents"]), int(invoice["tax_cents"])
    if tax > amount:
        raise StateError(f"supplier invoice {invoice_code} tax exceeds its amount")
    centre = ""
    plant_code = ""
    if cost_centre_code:
        centre_row = gl.get_cost_centre(db, cost_centre_code)
        centre = cost_centre_code
        plant_code = str(centre_row["plant_code"] or "")
    purchases = (gl.mapped_account(db, "purchases"), amount - tax, 0, centre, plant_code)
    lines: list[gl.Line] = [purchases]
    if tax:
        lines.append(_line(db, "input_tax", debit=tax))
    lines.append(_line(db, "accounts_payable", credit=amount))
    return gl.create_entry(
        db,
        actor,
        _entry_code("SINV", invoice_code),
        str(invoice["issued_on"]),
        lines,
        memo=f"supplier invoice {invoice_code} from {invoice['supplier_code']}",
        source_kind="supplier_invoice",
        source_code=invoice_code,
    )


@mutation
def journal_supplier_payment(db: Database, actor: str, payment_code: str) -> Row:
    payment = fetch_by_code(
        db,
        "SELECT sp.*, si.code AS invoice_code FROM supplier_payments sp"
        " JOIN supplier_invoices si ON si.id = sp.supplier_invoice_id WHERE sp.code = ?",
        payment_code,
        "supplier payment",
    )
    amount = int(payment["amount_cents"])
    lines = [_line(db, "accounts_payable", debit=amount), _line(db, "cash", credit=amount)]
    return gl.create_entry(
        db,
        actor,
        _entry_code("SPAY", payment_code),
        str(payment["paid_on"]),
        lines,
        memo=f"supplier payment {payment_code} for {payment['invoice_code']}",
        source_kind="supplier_payment",
        source_code=payment_code,
    )


@mutation
def journal_deposit(db: Database, actor: str, deposit_code: str) -> Row:
    deposit = fetch_by_code(
        db,
        "SELECT d.*, c.code AS customer_code FROM deposits d"
        " JOIN customers c ON c.id = d.customer_id WHERE d.code = ?",
        deposit_code,
        "deposit",
    )
    amount = int(deposit["amount_cents"])
    lines = [_line(db, "cash", debit=amount), _line(db, "deposits_held", credit=amount)]
    return gl.create_entry(
        db,
        actor,
        _entry_code("DEP", deposit_code),
        str(deposit["received_on"]),
        lines,
        memo=f"deposit {deposit_code} from {deposit['customer_code']}",
        source_kind="deposit",
        source_code=deposit_code,
    )


_GENERATORS = (
    (
        "invoice",
        "SELECT code FROM invoices WHERE status IN ('issued', 'overdue', 'paid')"
        " AND issued_on BETWEEN ? AND ? ORDER BY code",
        journal_invoice,
    ),
    (
        "credit_note",
        "SELECT code FROM credit_notes WHERE status = 'issued'"
        " AND substr(created_at, 1, 10) BETWEEN ? AND ? ORDER BY code",
        journal_credit_note,
    ),
    (
        "customer_payment",
        "SELECT code FROM customer_payments WHERE paid_on BETWEEN ? AND ? ORDER BY code",
        journal_customer_payment,
    ),
    (
        "supplier_invoice",
        "SELECT code FROM supplier_invoices"
        " WHERE status IN ('approved', 'paid') AND issued_on BETWEEN ? AND ? ORDER BY code",
        journal_supplier_invoice,
    ),
    (
        "supplier_payment",
        "SELECT code FROM supplier_payments WHERE paid_on BETWEEN ? AND ? ORDER BY code",
        journal_supplier_payment,
    ),
    (
        "deposit",
        "SELECT code FROM deposits WHERE received_on BETWEEN ? AND ? ORDER BY code",
        journal_deposit,
    ),
)


@mutation
def generate_journals(
    db: Database, actor: str, period_start: str, period_end: str
) -> dict[str, Any]:
    """Journal every unjournalled operational event in a period."""
    start, end = parse_period(period_start, period_end)
    created: list[str] = []
    skipped: list[str] = []
    for source_kind, sql, generator in _GENERATORS:
        for row in db.query(sql, (start.isoformat(), end.isoformat())):
            code = str(row["code"])
            if _already(db, source_kind, code):
                skipped.append(f"{source_kind}:{code}")
                continue
            try:
                entry = generator(db, actor, code)
            except ConflictError:
                skipped.append(f"{source_kind}:{code}")
                continue
            created.append(str(entry["code"]))
    db.audit(
        actor, "gl.generate", "journal_entry", 0, {"created": len(created), "skipped": len(skipped)}
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "created": created,
        "skipped": skipped,
    }


@mutation
def post_drafts(db: Database, actor: str, period_start: str, period_end: str) -> dict[str, Any]:
    """Post every draft entry dated in a period; report refusals."""
    start, end = parse_period(period_start, period_end)
    posted: list[str] = []
    refused: list[dict[str, str]] = []
    rows = db.query(
        "SELECT code FROM journal_entries WHERE status = 'draft'"
        " AND entry_date BETWEEN ? AND ? ORDER BY entry_date, code",
        (start.isoformat(), end.isoformat()),
    )
    for row in rows:
        code = str(row["code"])
        try:
            gl.post_entry(db, actor, code)
        except StateError as exc:
            refused.append({"code": code, "reason": str(exc)})
        else:
            posted.append(code)
    return {"posted": posted, "refused": refused}
