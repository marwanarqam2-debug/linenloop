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
from linenloop.charges import (
    add_charge,
    dispute_charge,
    generate_charges,
    get_charge,
    list_charges,
    reinstate_charge,
    waive_charge,
)
from linenloop.cli.common import actor_from, add_group, add_leaf
from linenloop.db import Database
from linenloop.money import parse_cents
from linenloop.rate_cards import (
    assign_card,
    create_card,
    get_card,
    list_assignments,
    list_card_lines,
    list_cards,
    remove_card_line,
    set_card_line,
    set_card_status,
)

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

    card = add_group(groups, "rate-card", "negotiated pricing with volume tiers")
    p = add_leaf(
        card,
        "create",
        "create a draft rate card",
        lambda db, a: (create_card(db, actor_from(a), a.code, a.name), 0),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p = add_leaf(
        card,
        "line",
        "set a tier price on a draft card",
        lambda db, a: (
            set_card_line(
                db,
                actor_from(a),
                a.code,
                a.item,
                a.min_quantity,
                parse_cents(a.rental, "rental price"),
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--min-quantity", type=int, required=True)
    p.add_argument("--rental", required=True, help="rental price per piece at this tier")
    p = add_leaf(
        card,
        "remove-line",
        "remove a tier from a draft card",
        lambda db, a: (remove_card_line(db, actor_from(a), a.code, a.item, a.min_quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--min-quantity", type=int, required=True)
    p = add_leaf(
        card, "list", "list rate cards", lambda db, a: (list_cards(db, a.status, a.limit), 0)
    )
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(card, "show", "show one rate card", lambda db, a: (get_card(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(card, "lines", "list tier prices", lambda db, a: (list_card_lines(db, a.code), 0))
    p.add_argument("code")
    for verb, status in (("activate", "active"), ("retire", "retired")):
        p = add_leaf(
            card,
            verb,
            f"mark a rate card {status}",
            lambda db, a, status=status: (set_card_status(db, actor_from(a), a.code, status), 0),
        )
        p.add_argument("code")
    p = add_leaf(
        card,
        "assign",
        "assign a card to a contract from an effective date",
        lambda db, a: (
            assign_card(
                db, actor_from(a), a.contract, a.code, a.effective_from, a.effective_to, a.note
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--contract", required=True)
    p.add_argument("--effective-from", required=True)
    p.add_argument("--effective-to")
    p.add_argument("--note", default="")
    p = add_leaf(
        card,
        "assignments",
        "list a contract's rate-card assignments",
        lambda db, a: (list_assignments(db, a.contract), 0),
    )
    p.add_argument("--contract", required=True)

    charge = add_group(groups, "charge", "loss and damage charges")
    p = add_leaf(
        charge,
        "generate",
        "generate charges from a delivery's variance",
        lambda db, a: (
            generate_charges(
                db,
                actor_from(a),
                a.delivery,
                tolerance=a.tolerance,
                damage_unit_cents=(
                    parse_cents(a.damage_unit, "damage unit price") if a.damage_unit else None
                ),
            ),
            0,
        ),
    )
    p.add_argument("--delivery", required=True)
    p.add_argument(
        "--tolerance", type=int, default=0, help="collected shortfall forgiven before charging"
    )
    p.add_argument("--damage-unit", help="unit price for damaged pieces, e.g. 6.00")
    p = add_leaf(
        charge,
        "add",
        "record a manual charge",
        lambda db, a: (
            add_charge(
                db,
                actor_from(a),
                a.code,
                a.customer,
                a.item,
                a.kind,
                a.quantity,
                a.incurred_on,
                unit_cents=parse_cents(a.unit, "unit price") if a.unit else None,
                reason=a.reason,
            ),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--item", required=True)
    p.add_argument("--kind", required=True, choices=("loss", "damage"))
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--incurred-on", required=True)
    p.add_argument("--unit", help="unit price; loss defaults to replacement price")
    p.add_argument("--reason", default="")
    p = add_leaf(
        charge,
        "list",
        "list charges",
        lambda db, a: (list_charges(db, a.customer, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(charge, "show", "show one charge", lambda db, a: (get_charge(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        charge,
        "waive",
        "write a charge off with a reason",
        lambda db, a: (waive_charge(db, actor_from(a), a.code, a.reason), 0),
    )
    p.add_argument("code")
    p.add_argument("--reason", required=True)
    p = add_leaf(
        charge,
        "dispute",
        "park a charge while the customer queries it",
        lambda db, a: (dispute_charge(db, actor_from(a), a.code, a.reason), 0),
    )
    p.add_argument("code")
    p.add_argument("--reason", default="")
    p = add_leaf(
        charge,
        "reinstate",
        "return a disputed charge to pending",
        lambda db, a: (reinstate_charge(db, actor_from(a), a.code), 0),
    )
    p.add_argument("code")
