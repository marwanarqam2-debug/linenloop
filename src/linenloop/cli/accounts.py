"""Invoice command group: billing, payments and overdue handling."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop.billing import (
    add_invoice_line,
    generate_invoice,
    get_invoice,
    issue_invoice,
    list_invoice_lines,
    list_invoices,
    mark_overdue,
    record_payment,
    void_invoice,
)
from linenloop.cli.common import actor_from, add_group, add_leaf
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _invoice_generate(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return generate_invoice(
        db,
        actor_from(args),
        args.code,
        args.customer,
        args.period_start,
        args.period_end,
        tax_rate_bps=args.tax_bps,
    ), 0


def _mark_overdue(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    rows = mark_overdue(db, actor_from(args), args.as_of)
    return rows, 1 if rows else 0


def register(groups: SubParsers) -> None:
    invoice = add_group(groups, "invoice", "invoicing and payments")
    p = add_leaf(invoice, "generate", "generate from delivered quantities", _invoice_generate)
    p.add_argument("--code", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    p.add_argument("--tax-bps", type=int, default=0, help="tax rate in basis points")
    p = add_leaf(
        invoice,
        "line",
        "add a manual line to a draft",
        lambda db, a: (
            add_invoice_line(
                db,
                actor_from(a),
                a.code,
                a.description,
                a.quantity,
                parse_cents(a.unit, "unit price"),
                a.item,
                a.tax_bps,
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--description", required=True)
    p.add_argument("--quantity", type=int, default=1)
    p.add_argument("--unit", required=True)
    p.add_argument("--item")
    p.add_argument("--tax-bps", type=int, default=0)
    p = add_leaf(
        invoice,
        "list",
        "list invoices",
        lambda db, a: (list_invoices(db, a.customer, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(invoice, "show", "show one invoice", lambda db, a: (get_invoice(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        invoice, "lines", "list invoice lines", lambda db, a: (list_invoice_lines(db, a.code), 0)
    )
    p.add_argument("code")
    p = add_leaf(
        invoice,
        "issue",
        "issue a draft invoice",
        lambda db, a: (issue_invoice(db, actor_from(a), a.code, a.on), 0),
    )
    p.add_argument("code")
    p.add_argument("--on", required=True)
    p = add_leaf(
        invoice,
        "pay",
        "record a payment",
        lambda db, a: (
            record_payment(
                db,
                actor_from(a),
                a.code,
                parse_cents(a.amount, "payment amount"),
                a.method,
                a.on,
                a.reference,
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--amount", required=True)
    p.add_argument("--method", required=True)
    p.add_argument("--on", required=True)
    p.add_argument("--reference", default="")
    p = add_leaf(
        invoice,
        "void",
        "void an unpaid invoice",
        lambda db, a: (void_invoice(db, actor_from(a), a.code), 0),
    )
    p.add_argument("code")
    p = add_leaf(invoice, "mark-overdue", "flip past-due invoices to overdue", _mark_overdue)
    p.add_argument("--as-of", required=True)
