"""Build LLX1 documents from stored deliveries and invoices."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from linenloop import edi
from linenloop.billing import get_invoice, list_invoice_lines
from linenloop.db import Database
from linenloop.deliveries import get_delivery, list_delivery_lines
from linenloop.errors import EnvironmentError_


def delivery_document(db: Database, code: str) -> edi.Document:
    delivery = get_delivery(db, code)
    lines = [
        {
            "item_code": line["item_code"],
            "kind": line["kind"],
            "quantity_planned": int(line["quantity_planned"]),
            "quantity_actual": int(line["quantity_actual"] or 0),
        }
        for line in list_delivery_lines(db, code)
    ]
    return edi.Document(
        "delivery",
        {
            "code": delivery["code"],
            "contract_code": delivery["contract_code"],
            "customer_code": delivery["customer_code"],
            "scheduled_on": delivery["scheduled_on"],
            "status": delivery["status"],
        },
        lines,
    )


def invoice_document(db: Database, code: str) -> edi.Document:
    invoice = get_invoice(db, code)
    lines = [
        {
            "description": line["description"],
            "quantity": int(line["quantity"]),
            "unit_cents": int(line["unit_cents"]),
            "amount_cents": int(line["amount_cents"]),
        }
        for line in list_invoice_lines(db, code)
    ]
    return edi.Document(
        "invoice",
        {
            "code": invoice["code"],
            "customer_code": invoice["customer_code"],
            "period_start": invoice["period_start"],
            "period_end": invoice["period_end"],
            "subtotal_cents": int(invoice["subtotal_cents"]),
            "tax_cents": int(invoice["tax_cents"]),
            "total_cents": int(invoice["total_cents"]),
            "due_on": invoice["due_on"],
        },
        lines,
    )


@dataclass(frozen=True)
class ExportRequest:
    sender: str
    receiver: str
    created_on: str
    control: int
    delivery_codes: list[str] = field(default_factory=list)
    invoice_codes: list[str] = field(default_factory=list)


def export_edi(db: Database, request: ExportRequest) -> str:
    documents = [delivery_document(db, code) for code in request.delivery_codes]
    documents += [invoice_document(db, code) for code in request.invoice_codes]
    return edi.render_interchange(
        edi.Interchange(
            request.sender,
            request.receiver,
            request.created_on,
            request.control,
            documents,
        )
    )


def write_edi_export(db: Database, path: str | Path, request: ExportRequest) -> Path:
    target = Path(path)
    try:
        target.write_text(export_edi(db, request), encoding="utf-8")
    except OSError as exc:
        raise EnvironmentError_(f"cannot write EDI export {path}: {exc}") from exc
    return target


def parse_edi_file(path: str | Path) -> edi.Interchange:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise EnvironmentError_(f"cannot read EDI file {path}: {exc}") from exc
    return edi.parse_interchange(text)
