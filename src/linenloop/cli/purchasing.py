"""Purchasing command groups: suppliers, orders, receipts, invoices.

Handlers are named functions and registrations are tables, so each
group reads as a catalogue: verb, help, handler, arguments.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    purchase_orders,
    receipts,
    suppliers,
)
from linenloop.cli import common as c
from linenloop.cli import purchasing_invoices
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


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


# --- report handlers --------------------------------------------------------


def register(groups: SubParsers) -> None:
    purchasing_invoices.register(groups)
    _register_suppliers(groups)
    _register_orders(groups)
    _register_receipts(groups)
