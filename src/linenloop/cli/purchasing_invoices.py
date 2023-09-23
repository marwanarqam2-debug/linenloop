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


def _invoices_list(db: Database, a: Args) -> Result:
    return supplier_invoices.list_supplier_invoices(db, a.status, a.supplier), 0


def _invoice_match(db: Database, a: Args) -> Result:
    row = supplier_invoices.match_supplier_invoice(
        db, c.actor_from(a), a.code, a.price_tolerance_bps
    )
    return row, 1 if row["status"] == "disputed" else 0


def _invoice_pay(db: Database, a: Args) -> Result:
    return supplier_invoices.pay_supplier_invoice(
        db,
        c.actor_from(a),
        a.payment_code,
        a.code,
        parse_cents(a.amount, "payment amount"),
        a.on,
        method=a.method,
        reference=a.reference,
    ), 0


def _payables_ageing(db: Database, a: Args) -> Result:
    return supplier_invoices.payables_ageing(db, a.as_of), 0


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
                ("code", int_arg("--price-tolerance-bps", 100)),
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
            "ageing": ("payables ageing buckets", _payables_ageing, (req("--as-of"),)),
        },
    )
    c.list_leaf(g, "list supplier invoices", _invoices_list, "--status", "--supplier")
    c.show_leaf(g, "supplier invoice", supplier_invoices.get_supplier_invoice)
    c.code_leaf(
        g, "approve", "approve a matched invoice", supplier_invoices.approve_supplier_invoice
    )


def _price_variance(db: Database, a: Args) -> Result:
    return purchasing_reports.price_variance(db), 0


def _lead_time(db: Database, a: Args) -> Result:
    return purchasing_reports.lead_time_performance(db), 0


def _commitments(db: Database, a: Args) -> Result:
    return purchasing_reports.open_commitments(db), 0


def _storage_audit(db: Database, a: Args) -> Result:
    return c.negative(chemical_safety.storage_audit(db, a.plant))


def _hazard_summary(db: Database, a: Args) -> Result:
    return chemical_safety.hazard_summary(db), 0


def _register_reports(groups: SubParsers) -> None:
    g = c.add_group(groups, "purchasing-report", "purchasing analysis")
    c.register_table(
        g,
        {
            "price-variance": ("catalogue vs last ordered price", _price_variance, ()),
            "lead-time": ("promised vs actual delivery days", _lead_time, ()),
            "commitments": ("value ordered but not yet received", _commitments, ()),
            "storage-audit": (
                "incompatible chemicals sharing a location (exit 1 when any)",
                _storage_audit,
                ("--plant",),
            ),
            "hazard-summary": ("stock per hazard class", _hazard_summary, ()),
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
