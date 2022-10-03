"""Purchasing command groups: suppliers, orders, receipts, invoices.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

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


# --- supplier handlers ------------------------------------------------------


def _supplier_add(db: Database, a: Args) -> Result:
    return suppliers.add_supplier(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        email=a.email,
        phone=a.phone,
        address=a.address,
        payment_terms_days=a.payment_terms,
        lead_time_days=a.lead_time,
    ), 0


def _suppliers_list(db: Database, a: Args) -> Result:
    return suppliers.list_suppliers(db, a.status, a.limit), 0


def _product_add(db: Database, a: Args) -> Result:
    return suppliers.add_supplier_product(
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
    ), 0


def _products(db: Database, a: Args) -> Result:
    return suppliers.list_supplier_products(db, a.supplier), 0


def _cheapest(db: Database, a: Args) -> Result:
    return suppliers.cheapest_source(db, a.consumable), 0


def _register_suppliers(groups: SubParsers) -> None:
    g = c.add_group(groups, "supplier", "suppliers and their catalogues")
    c.register_table(
        g,
        {
            "add": (
                "add a supplier",
                _supplier_add,
                (
                    req("--code"),
                    req("--name"),
                    dft("--email", ""),
                    dft("--phone", ""),
                    dft("--address", ""),
                    int_arg("--payment-terms", 30),
                    int_arg("--lead-time", 7),
                ),
            ),
            "product-add": (
                "add a catalogue product to a supplier",
                _product_add,
                (
                    req("--supplier"),
                    req("--sku"),
                    req("--name"),
                    req("--price"),
                    dft("--unit", "each"),
                    "--consumable",
                    "--item",
                    int_arg("--pack-quantity", 1),
                    int_arg("--min-order", 1),
                ),
            ),
            "products": ("list a supplier catalogue", _products, (req("--supplier"),)),
            "cheapest": ("cheapest sources for a consumable", _cheapest, (req("--consumable"),)),
        },
    )
    c.list_leaf(g, "list suppliers with payables", _suppliers_list, "--status")
    c.show_leaf(g, "supplier", suppliers.get_supplier)
    c.register_status_verbs(
        g,
        "supplier",
        (("activate", "active"), ("suspend", "suspended"), ("close", "closed")),
        suppliers.set_supplier_status,
    )


# --- purchase order handlers ------------------------------------------------


def _order_create(db: Database, a: Args) -> Result:
    return purchase_orders.create_purchase_order(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        plant_code=a.plant,
        ordered_on=a.ordered,
        expected_on=a.expected,
        notes=a.notes,
    ), 0


def _order_line(db: Database, a: Args) -> Result:
    return purchase_orders.add_po_line(db, c.actor_from(a), a.code, a.sku, a.quantity), 0


def _orders_list(db: Database, a: Args) -> Result:
    return purchase_orders.list_purchase_orders(db, a.status, a.supplier, a.limit), 0


def _order_lines(db: Database, a: Args) -> Result:
    return purchase_orders.list_po_lines(db, a.code), 0


def _order_send(db: Database, a: Args) -> Result:
    return purchase_orders.send_purchase_order(db, c.actor_from(a), a.code, a.ordered), 0


def _order_cancel(db: Database, a: Args) -> Result:
    return purchase_orders.cancel_purchase_order(db, c.actor_from(a), a.code, a.reason), 0


def _orders_overdue(db: Database, a: Args) -> Result:
    return c.negative(purchase_orders.overdue_purchase_orders(db, a.as_of))


def _register_orders(groups: SubParsers) -> None:
    g = c.add_group(groups, "purchase-order", "purchase orders")
    c.register_table(
        g,
        {
            "create": (
                "draft a purchase order",
                _order_create,
                (
                    req("--code"),
                    req("--supplier"),
                    "--plant",
                    "--ordered",
                    "--expected",
                    dft("--notes", ""),
                ),
            ),
            "line": (
                "add a catalogue line to a draft order",
                _order_line,
                ("code", req("--sku"), int_arg("--quantity")),
            ),
            "lines": ("list purchase order lines", _order_lines, ("code",)),
            "send": ("send an approved order", _order_send, ("code", "--ordered")),
            "cancel": (
                "cancel an order with nothing received",
                _order_cancel,
                ("code", dft("--reason", "")),
            ),
            "overdue": (
                "orders past expected delivery (exit 1 when any)",
                _orders_overdue,
                (req("--as-of"),),
            ),
        },
    )
    c.list_leaf(g, "list purchase orders", _orders_list, "--status", "--supplier")
    c.show_leaf(g, "purchase order", purchase_orders.get_purchase_order)
    c.code_leaf(
        g, "approve", "approve an order (second person)", purchase_orders.approve_purchase_order
    )


# --- receipt handlers -------------------------------------------------------


def _receipt_record(db: Database, a: Args) -> Result:
    return receipts.record_receipt(
        db,
        c.actor_from(a),
        a.code,
        a.purchase_order,
        c.parse_quantities(a.accepted, "accepted"),
        a.on,
        rejected=c.parse_quantities(a.rejected, "rejected"),
        rejection_reason=a.rejection_reason,
        notes=a.notes,
    ), 0


def _receipts_list(db: Database, a: Args) -> Result:
    return receipts.list_receipts(db, a.purchase_order), 0


def _receipt_lines(db: Database, a: Args) -> Result:
    return receipts.list_receipt_lines(db, a.code), 0


def _register_receipts(groups: SubParsers) -> None:
    g = c.add_group(groups, "receipt", "goods receipts against orders")
    c.register_table(
        g,
        {
            "record": (
                "record goods received (accepted/rejected as SKU=qty)",
                _receipt_record,
                (
                    req("--code"),
                    req("--purchase-order"),
                    req("--accepted"),
                    req("--on"),
                    dft("--rejected", ""),
                    dft("--rejection-reason", ""),
                    dft("--notes", ""),
                ),
            ),
            "lines": ("list receipt lines", _receipt_lines, ("code",)),
        },
    )
    c.list_leaf(g, "list goods receipts", _receipts_list, "--purchase-order")
    c.show_leaf(g, "receipt", receipts.get_receipt)


# --- supplier invoice handlers ----------------------------------------------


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


# --- report handlers --------------------------------------------------------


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
    _register_suppliers(groups)
    _register_orders(groups)
    _register_receipts(groups)
    _register_invoices(groups)
    _register_reports(groups)
