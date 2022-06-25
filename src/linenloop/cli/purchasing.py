"""Purchasing command groups: suppliers, orders, receipts, invoices."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import (
    chemical_safety,
    purchase_orders,
    purchasing_reports,
    receipts,
    supplier_invoices,
    supplier_scorecard,
    suppliers,
)
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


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


def _register_suppliers(groups: SubParsers) -> None:
    group = c.add_group(groups, "supplier", "suppliers and their catalogues")
    c.leaf(
        group,
        "add",
        "add a supplier",
        lambda db, a: (
            suppliers.add_supplier(
                db,
                c.actor_from(a),
                a.code,
                a.name,
                email=a.email,
                phone=a.phone,
                address=a.address,
                payment_terms_days=a.payment_terms,
                lead_time_days=a.lead_time,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--name"),
        c.defaulted("--email", ""),
        c.defaulted("--phone", ""),
        c.defaulted("--address", ""),
        c.integer("--payment-terms", 30),
        c.integer("--lead-time", 7),
    )
    c.list_leaf(
        group,
        "list suppliers with payables",
        lambda db, a: (suppliers.list_suppliers(db, a.status, a.limit), 0),
        "--status",
    )
    c.show_leaf(group, "supplier", suppliers.get_supplier)
    c.register_status_verbs(
        group,
        "supplier",
        (("activate", "active"), ("suspend", "suspended"), ("close", "closed")),
        suppliers.set_supplier_status,
    )
    c.leaf(
        group,
        "product-add",
        "add a catalogue product to a supplier",
        lambda db, a: (
            suppliers.add_supplier_product(
                db,
                c.actor_from(a),
                a.supplier,
                a.sku,
                a.name,
                parse_cents(a.price, "unit price"),
                unit=a.unit,
                consumable_code=a.consumable,
                item_code=a.item,
                pack_quantity=a.pack_quantity,
                min_order_quantity=a.min_order,
            ),
            0,
        ),
        c.required("--supplier"),
        c.required("--sku"),
        c.required("--name"),
        c.required("--price"),
        c.defaulted("--unit", "each"),
        "--consumable",
        "--item",
        c.integer("--pack-quantity", 1),
        c.integer("--min-order", 1),
    )
    c.leaf(
        group,
        "products",
        "list a supplier catalogue",
        lambda db, a: (suppliers.list_supplier_products(db, a.supplier), 0),
        c.required("--supplier"),
    )
    c.leaf(
        group,
        "cheapest",
        "cheapest sources for a consumable",
        lambda db, a: (suppliers.cheapest_source(db, a.consumable), 0),
        c.required("--consumable"),
    )


def _register_orders(groups: SubParsers) -> None:
    group = c.add_group(groups, "purchase-order", "purchase orders")
    c.leaf(
        group,
        "create",
        "draft a purchase order",
        lambda db, a: (
            purchase_orders.create_purchase_order(
                db,
                c.actor_from(a),
                a.code,
                a.supplier,
                plant_code=a.plant,
                ordered_on=a.ordered,
                expected_on=a.expected,
                notes=a.notes,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--supplier"),
        "--plant",
        "--ordered",
        "--expected",
        c.defaulted("--notes", ""),
    )
    c.leaf(
        group,
        "line",
        "add a catalogue line to a draft order",
        lambda db, a: (
            purchase_orders.add_po_line(db, c.actor_from(a), a.code, a.sku, a.quantity),
            0,
        ),
        "code",
        c.required("--sku"),
        c.integer("--quantity"),
    )
    c.list_leaf(
        group,
        "list purchase orders",
        lambda db, a: (purchase_orders.list_purchase_orders(db, a.status, a.supplier, a.limit), 0),
        "--status",
        "--supplier",
    )
    c.show_leaf(group, "purchase order", purchase_orders.get_purchase_order)
    c.leaf(
        group,
        "lines",
        "list purchase order lines",
        lambda db, a: (purchase_orders.list_po_lines(db, a.code), 0),
        "code",
    )
    c.code_leaf(
        group, "approve", "approve an order (second person)", purchase_orders.approve_purchase_order
    )
    c.leaf(
        group,
        "send",
        "send an approved order",
        lambda db, a: (
            purchase_orders.send_purchase_order(db, c.actor_from(a), a.code, a.ordered),
            0,
        ),
        "code",
        "--ordered",
    )
    c.leaf(
        group,
        "cancel",
        "cancel an order with nothing received",
        lambda db, a: (
            purchase_orders.cancel_purchase_order(db, c.actor_from(a), a.code, a.reason),
            0,
        ),
        "code",
        c.defaulted("--reason", ""),
    )

    def overdue(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = purchase_orders.overdue_purchase_orders(db, a.as_of)
        return rows, 1 if rows else 0

    c.leaf(
        group,
        "overdue",
        "orders past expected delivery (exit 1 when any)",
        overdue,
        c.required("--as-of"),
    )


def _register_receipts(groups: SubParsers) -> None:
    group = c.add_group(groups, "receipt", "goods receipts against orders")
    c.leaf(
        group,
        "record",
        "record goods received (accepted/rejected as SKU=qty)",
        lambda db, a: (
            receipts.record_receipt(
                db,
                c.actor_from(a),
                a.code,
                a.purchase_order,
                c.parse_quantities(a.accepted, "accepted"),
                a.on,
                rejected=c.parse_quantities(a.rejected, "rejected"),
                rejection_reason=a.rejection_reason,
                notes=a.notes,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--purchase-order"),
        c.required("--accepted"),
        c.required("--on"),
        c.defaulted("--rejected", ""),
        c.defaulted("--rejection-reason", ""),
        c.defaulted("--notes", ""),
    )
    c.list_leaf(
        group,
        "list goods receipts",
        lambda db, a: (receipts.list_receipts(db, a.purchase_order), 0),
        "--purchase-order",
    )
    c.show_leaf(group, "receipt", receipts.get_receipt)
    c.leaf(
        group,
        "lines",
        "list receipt lines",
        lambda db, a: (receipts.list_receipt_lines(db, a.code), 0),
        "code",
    )


def _register_invoices(groups: SubParsers) -> None:
    group = c.add_group(groups, "supplier-invoice", "supplier invoices and three-way match")
    c.leaf(
        group,
        "record",
        "record a supplier invoice (lines as SKU=qty@price)",
        lambda db, a: (
            supplier_invoices.record_supplier_invoice(
                db,
                c.actor_from(a),
                a.code,
                a.supplier,
                a.number,
                a.issued,
                _parse_invoice_lines(a.lines),
                purchase_order_code=a.purchase_order,
                tax_cents=parse_cents(a.tax, "tax"),
            ),
            0,
        ),
        c.required("--code"),
        c.required("--supplier"),
        c.required("--number"),
        c.required("--issued"),
        c.required("--lines"),
        "--purchase-order",
        c.defaulted("--tax", "0"),
    )
    c.list_leaf(
        group,
        "list supplier invoices",
        lambda db, a: (supplier_invoices.list_supplier_invoices(db, a.status, a.supplier), 0),
        "--status",
        "--supplier",
    )
    c.show_leaf(group, "supplier invoice", supplier_invoices.get_supplier_invoice)

    def match(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        row = supplier_invoices.match_supplier_invoice(
            db, c.actor_from(a), a.code, a.price_tolerance_bps
        )
        return row, 1 if row["status"] == "disputed" else 0

    c.leaf(
        group,
        "match",
        "three-way match (exit 1 when disputed)",
        match,
        "code",
        c.integer("--price-tolerance-bps", 100),
    )
    c.code_leaf(
        group, "approve", "approve a matched invoice", supplier_invoices.approve_supplier_invoice
    )
    c.leaf(
        group,
        "pay",
        "pay an approved invoice",
        lambda db, a: (
            supplier_invoices.pay_supplier_invoice(
                db,
                c.actor_from(a),
                a.payment_code,
                a.code,
                parse_cents(a.amount, "payment amount"),
                a.on,
                method=a.method,
                reference=a.reference,
            ),
            0,
        ),
        "code",
        c.required("--payment-code"),
        c.required("--amount"),
        c.required("--on"),
        c.defaulted("--method", "bank_transfer"),
        c.defaulted("--reference", ""),
    )
    c.leaf(
        group,
        "ageing",
        "payables ageing buckets",
        lambda db, a: (supplier_invoices.payables_ageing(db, a.as_of), 0),
        c.required("--as-of"),
    )


def register(groups: SubParsers) -> None:
    _register_suppliers(groups)
    _register_orders(groups)
    _register_receipts(groups)
    _register_invoices(groups)
    _register_reports(groups)


def _register_reports(groups: SubParsers) -> None:
    group = c.add_group(groups, "purchasing-report", "purchasing analysis")
    c.period_leaf(
        group, "spend", "invoiced and paid spend per supplier", purchasing_reports.supplier_spend
    )
    c.leaf(
        group,
        "price-variance",
        "catalogue vs last ordered price",
        lambda db, a: (purchasing_reports.price_variance(db), 0),
    )
    c.leaf(
        group,
        "lead-time",
        "promised vs actual delivery days",
        lambda db, a: (purchasing_reports.lead_time_performance(db), 0),
    )
    c.leaf(
        group,
        "commitments",
        "value ordered but not yet received",
        lambda db, a: (purchasing_reports.open_commitments(db), 0),
    )
    c.period_leaf(
        group, "receipt-accuracy", "accepted vs rejected packs", purchasing_reports.receipt_accuracy
    )
    c.period_leaf(group, "scorecard", "supplier scorecards", supplier_scorecard.scorecard)
    c.leaf(
        group,
        "storage-audit",
        "incompatible chemicals sharing a location (exit 1 when any)",
        lambda db, a: (
            (rows := chemical_safety.storage_audit(db, a.plant)),
            1 if rows else 0,
        ),
        "--plant",
    )
    c.leaf(
        group,
        "hazard-summary",
        "stock per hazard class",
        lambda db, a: (chemical_safety.hazard_summary(db), 0),
    )
