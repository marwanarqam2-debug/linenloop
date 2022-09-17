"""Customer documents: invoice, statement and delivery note.

A document is built once as structured data, rendered to text or
HTML, and stored with its SHA-256 so the exact artefact a customer
received can be reproduced and verified later. Rendering is pure:
the same structured document always renders byte-identically, which
is what makes the stored hash meaningful.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from linenloop import validation as v
from linenloop.billing import get_invoice, list_invoice_lines
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery, list_delivery_lines
from linenloop.documents_html import render_html
from linenloop.errors import StateError
from linenloop.money import format_cents
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.statements import customer_statement

DOCUMENT_KINDS = ("invoice", "statement", "delivery_note")
DOCUMENT_FORMATS = ("text", "html", "json")


def invoice_document(db: Database, invoice_code: str) -> dict[str, Any]:
    invoice = get_invoice(db, invoice_code)
    customer = get_customer(db, str(invoice["customer_code"]))
    lines = [
        {
            "item_code": line["item_code"] or "",
            "description": line["description"],
            "quantity": int(line["quantity"]),
            "unit_cents": int(line["unit_cents"]),
            "amount_cents": int(line["amount_cents"]),
        }
        for line in list_invoice_lines(db, invoice_code)
    ]
    return {
        "kind": "invoice",
        "title": f"Invoice {invoice_code}",
        "customer": _customer_block(customer),
        "meta": {
            "invoice_code": invoice_code,
            "status": invoice["status"],
            "period_start": invoice["period_start"],
            "period_end": invoice["period_end"],
            "issued_on": invoice["issued_on"] or "",
            "due_on": invoice["due_on"] or "",
        },
        "lines": lines,
        "totals": {
            "subtotal_cents": int(invoice["subtotal_cents"]),
            "tax_cents": int(invoice["tax_cents"]),
            "total_cents": int(invoice["total_cents"]),
            "paid_cents": int(invoice["paid_cents"]),
            "credit_cents": int(invoice["credit_cents"]),
            "balance_cents": int(invoice["balance_cents"]),
        },
    }


def statement_document(db: Database, run_code: str, customer_code: str) -> dict[str, Any]:
    statement = customer_statement(db, run_code, customer_code)
    customer = get_customer(db, customer_code)
    lines = [
        {"description": "Opening balance", "amount_cents": int(statement["opening_cents"])},
        {"description": "Invoiced in period", "amount_cents": int(statement["invoiced_cents"])},
        {"description": "Payments received", "amount_cents": -int(statement["paid_cents"])},
        {"description": "Credits issued", "amount_cents": -int(statement["credited_cents"])},
        {
            "description": "Deposits applied",
            "amount_cents": -int(statement["deposits_applied_cents"]),
        },
    ]
    return {
        "kind": "statement",
        "title": f"Statement {run_code} for {customer_code}",
        "customer": _customer_block(customer),
        "meta": {
            "run_code": run_code,
            "period_start": statement["period_start"],
            "period_end": statement["period_end"],
            "status": statement["status"],
        },
        "lines": lines,
        "totals": {"closing_cents": int(statement["closing_cents"])},
    }


def delivery_note_document(db: Database, delivery_code: str) -> dict[str, Any]:
    delivery = get_delivery(db, delivery_code)
    customer = get_customer(db, str(delivery["customer_code"]))
    lines = [
        {
            "item_code": line["item_code"],
            "kind": line["kind"],
            "quantity_planned": int(line["quantity_planned"]),
            "quantity_actual": line["quantity_actual"],
            "quantity_damaged": int(line["quantity_damaged"]),
        }
        for line in list_delivery_lines(db, delivery_code)
    ]
    return {
        "kind": "delivery_note",
        "title": f"Delivery note {delivery_code}",
        "customer": _customer_block(customer),
        "meta": {
            "delivery_code": delivery_code,
            "contract_code": delivery["contract_code"],
            "scheduled_on": delivery["scheduled_on"],
            "status": delivery["status"],
            "driver": delivery["driver"],
            "route_name": delivery["route_name"],
        },
        "lines": lines,
        "totals": {
            "delivered_pieces": sum(
                int(line["quantity_actual"] or 0) for line in lines if line["kind"] == "deliver"
            ),
            "collected_pieces": sum(
                int(line["quantity_actual"] or 0) for line in lines if line["kind"] == "collect"
            ),
            "damaged_pieces": sum(int(line["quantity_damaged"]) for line in lines),
        },
    }


def _customer_block(customer: Row) -> dict[str, Any]:
    return {
        "code": customer["code"],
        "name": customer["name"],
        "email": customer["email"],
        "address": customer["address"],
    }


def build_document(
    db: Database, kind: str, entity_code: str, customer_code: str | None = None
) -> dict[str, Any]:
    kind = v.require_choice(kind, DOCUMENT_KINDS, "document kind")
    if kind == "invoice":
        return invoice_document(db, entity_code)
    if kind == "delivery_note":
        return delivery_note_document(db, entity_code)
    if not customer_code:
        raise StateError("a statement document needs its customer code")
    return statement_document(db, entity_code, customer_code)


def render_text(document: dict[str, Any]) -> str:
    """Plain-text rendering: fixed layout, money as decimal amounts."""
    out: list[str] = [str(document["title"]), "=" * len(str(document["title"])), ""]
    customer = document["customer"]
    out.append(f"Customer: {customer['name']} ({customer['code']})")
    if customer.get("address"):
        out.append(f"Address: {customer['address']}")
    if customer.get("email"):
        out.append(f"Email: {customer['email']}")
    out.append("")
    for key, value in document["meta"].items():
        if value != "":
            out.append(f"{key.replace('_', ' ').title()}: {value}")
    out.append("")
    out.append("Lines:")
    for line in document["lines"]:
        out.append("  " + _text_line(document["kind"], line))
    out.append("")
    for key, value in document["totals"].items():
        label = key.removesuffix("_cents").replace("_", " ").title()
        shown = format_cents(int(value)) if key.endswith("_cents") else str(value)
        out.append(f"{label}: {shown}")
    return "\n".join(out) + "\n"


def _text_line(kind: str, line: dict[str, Any]) -> str:
    if kind == "invoice":
        return (
            f"{line['quantity']:>6} x {line['description']}"
            f" @ {format_cents(int(line['unit_cents']))}"
            f" = {format_cents(int(line['amount_cents']))}"
        )
    if kind == "statement":
        return f"{line['description']}: {format_cents(int(line['amount_cents']))}"
    actual = line["quantity_actual"]
    actual_text = "-" if actual is None else str(actual)
    damaged = f", damaged {line['quantity_damaged']}" if line["quantity_damaged"] else ""
    return (
        f"{line['kind']} {line['item_code']}: planned {line['quantity_planned']},"
        f" actual {actual_text}{damaged}"
    )


def render_json(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@mutation
def generate_document(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    entity_code: str,
    format: str = "text",
    customer_code: str | None = None,
) -> Row:
    """Build, render and store one document with its content hash."""
    code = v.require_code(code, "document code")
    ensure_new_code(db, "generated_documents", code, "document")
    format = v.require_choice(format, DOCUMENT_FORMATS, "document format")
    document = build_document(db, kind, entity_code, customer_code)
    renderers = {"text": render_text, "html": render_html, "json": render_json}
    content = renderers[format](document)
    customer = get_customer(db, str(document["customer"]["code"]))
    cursor = db.execute(
        "INSERT INTO generated_documents (code, kind, customer_id, entity_code, format,"
        " title, content, content_hash, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            document["kind"],
            customer["id"],
            entity_code,
            format,
            document["title"],
            content,
            content_hash(content),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "document.generate",
        "generated_document",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": document["kind"]},
    )
    return get_document(db, code)


def get_document(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT d.*, cu.code AS customer_code FROM generated_documents d"
        " JOIN customers cu ON cu.id = d.customer_id WHERE d.code = ?",
        code,
        "document",
        "document code",
    )
    row["hash_valid"] = content_hash(str(row["content"])) == row["content_hash"]
    return row


def list_documents(
    db: Database,
    customer_code: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if kind is not None:
        kind = v.require_choice(kind, DOCUMENT_KINDS, "document kind")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT d.id, d.code, d.kind, d.entity_code, d.format, d.title,"
        " d.content_hash, d.created_at, cu.code AS customer_code"
        " FROM generated_documents d JOIN customers cu ON cu.id = d.customer_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR d.kind = ?)"
        " ORDER BY d.id DESC LIMIT ?",
        (customer_code, customer_code, kind, kind, limit),
    )
