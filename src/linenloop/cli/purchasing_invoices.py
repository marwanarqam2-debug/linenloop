"""Supplier invoice and purchasing report command groups."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    chemical_safety,
    purchasing_reports,
    supplier_invoices,
    supplier_scorecard,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


def _parse_invoice_lines(text: str) -> dict[str, tuple[int, int]]:
    """``SKU=qty@price,SKU=qty@price`` with exact money parsing."""
    lines: dict[str, tuple[int, int]] = {}
    for part in text.split(","):
        sku, separator, rest = part.partition("=")
        quantity_text, at, price_text = rest.partition("@")
        if not separator or not at or not sku.strip():
            raise ValidationError(f"invoice lines look like SKU=qty@price: {part!r}")
        if sku.strip() in lines:
            raise ValidationError(f"invoice names sku {sku.strip()} twice")
        try:
            quantity = int(quantity_text.strip())
        except ValueError:
            raise ValidationError(f"invoice quantity is not a number: {part!r}") from None
        lines[sku.strip()] = (quantity, parse_cents(price_text.strip(), "unit price"))
    return lines


def _invoice_record(db: Database, a: Args) -> Result:
    return supplier_invoices.record_supplier_invoice(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        a.number,
        a.issued,
        _parse_invoice_lines(a.lines),
        purchase_order_code=a.purchase_order,
        tax_cents=parse_cents(a.tax, "tax"),
    ), 0


_invoices_list = c.call_handler(supplier_invoices.list_supplier_invoices, "status", "supplier")


def _invoice_match(db: Database, a: Args) -> Result:
    row = supplier_invoices.match_supplier_invoice(
        db, c.actor_from(a), a.code, a.price_tolerance_bps
    )
    return row, 1 if row["status"] == "disputed" else 0


_invoice_pay = c.call_handler(
    supplier_invoices.pay_supplier_invoice,
    "payment_code",
    "code",
    "amount",
    "on",
    actor=True,
    money=(("amount", "payment amount"),),
    kw={"method": "method", "reference": "reference"},
)


_payables_ageing = c.call_handler(supplier_invoices.payables_ageing, "as_of")


def _register_invoices(groups: SubParsers) -> None:
    g = c.add_group(groups, "supplier-invoice", "supplier invoices and three-way match")
    c.register_table(
        g,
        {
            "record": (
                "record a supplier invoice (lines as SKU=qty@price)",
                _invoice_record,
                (
                    req("--code"),
                    req("--supplier"),
                    req("--number"),
                    req("--issued"),
                    req("--lines"),
                    "--purchase-order",
                    dft("--tax", "0"),
                ),
            ),
            "match": (
                "three-way match (exit 1 when disputed)",
                _invoice_match,
                c.spec("=code price-tolerance-bps:int=100"),
            ),
            "pay": (
                "pay an approved invoice",
                _invoice_pay,
                (
                    "code",
                    req("--payment-code"),
                    req("--amount"),
                    req("--on"),
                    dft("--method", "bank_transfer"),
                    dft("--reference", ""),
                ),
            ),
            "ageing": ("payables ageing buckets", _payables_ageing, c.spec("as-of!")),
        },
    )
    c.list_leaf(g, "list supplier invoices", _invoices_list, "--status", "--supplier")
    c.show_leaf(g, "supplier invoice", supplier_invoices.get_supplier_invoice)
    c.code_leaf(
        g, "approve", "approve a matched invoice", supplier_invoices.approve_supplier_invoice
    )


_price_variance = c.call_handler(purchasing_reports.price_variance)


_lead_time = c.call_handler(purchasing_reports.lead_time_performance)


_commitments = c.call_handler(purchasing_reports.open_commitments)


def _storage_audit(db: Database, a: Args) -> Result:
    return c.negative(chemical_safety.storage_audit(db, a.plant))


_hazard_summary = c.call_handler(chemical_safety.hazard_summary)


def _register_reports(groups: SubParsers) -> None:
    g = c.add_group(groups, "purchasing-report", "purchasing analysis")
    c.register_table(
        g,
        {
            "price-variance": ("catalogue vs last ordered price", _price_variance, c.spec()),
            "lead-time": ("promised vs actual delivery days", _lead_time, c.spec()),
            "commitments": ("value ordered but not yet received", _commitments, c.spec()),
            "storage-audit": (
                "incompatible chemicals sharing a location (exit 1 when any)",
                _storage_audit,
                c.spec("plant"),
            ),
            "hazard-summary": ("stock per hazard class", _hazard_summary, c.spec()),
        },
    )
    c.period_leaf(
        g, "spend", "invoiced and paid spend per supplier", purchasing_reports.supplier_spend
    )
    c.period_leaf(
        g, "receipt-accuracy", "accepted vs rejected packs", purchasing_reports.receipt_accuracy
    )
    c.period_leaf(g, "scorecard", "supplier scorecards", supplier_scorecard.scorecard)


def register(groups: SubParsers) -> None:
    _register_invoices(groups)
    _register_reports(groups)
