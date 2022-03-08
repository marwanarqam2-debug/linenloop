"""Customer, item and contract command groups."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop.cli.common import actor_from, add_group, add_leaf, status_handler

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers
from linenloop.contacts import (
    add_contact,
    deactivate_contact,
    list_contacts,
    primary_contact,
    set_primary_contact,
)
from linenloop.contracts import (
    add_contract,
    get_contract,
    list_contract_lines,
    list_contracts,
    set_contract_line,
    set_contract_status,
)
from linenloop.customers import add_customer, get_customer, list_customers, set_customer_status
from linenloop.db import Database
from linenloop.inventory import customer_stock
from linenloop.items import add_item, get_item, list_items, retire_item, set_item_price
from linenloop.money import parse_cents
from linenloop.reports import customer_position
from linenloop.sites import add_site, get_site, list_sites, set_site_status


def _customer_add(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return add_customer(
        db,
        actor_from(args),
        args.code,
        args.name,
        args.kind,
        email=args.email,
        phone=args.phone,
        address=args.address,
        credit_limit_cents=parse_cents(args.credit_limit, "credit limit"),
        payment_terms_days=args.terms_days,
    ), 0


def _item_add(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return add_item(
        db,
        actor_from(args),
        args.code,
        args.name,
        args.category,
        parse_cents(args.rental, "rental price"),
        parse_cents(args.replacement, "replacement price"),
        size_label=args.size,
        fabric=args.fabric,
        weight_grams=args.weight_grams,
        wash_program=args.wash_program,
    ), 0


def _contract_add(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return add_contract(
        db,
        actor_from(args),
        args.code,
        args.customer,
        args.starts,
        ends_on=args.ends,
        delivery_weekdays=args.weekdays,
        minimum_charge_cents=parse_cents(args.minimum, "minimum charge"),
        site_code=args.site,
    ), 0


def _site_status_handler(status: str) -> Any:
    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return set_site_status(db, actor_from(args), args.customer, args.code, status), 0

    return handle


def register(groups: SubParsers) -> None:
    customer = add_group(groups, "customer", "customers that rent linen")
    p = add_leaf(customer, "add", "add a customer", _customer_add)
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument(
        "--kind", required=True, help="hotel, hospital, restaurant, spa, care_home, other"
    )
    p.add_argument("--email", default="")
    p.add_argument("--phone", default="")
    p.add_argument("--address", default="")
    p.add_argument("--credit-limit", default="0")
    p.add_argument("--terms-days", type=int, default=30)
    p = add_leaf(
        customer,
        "list",
        "list customers",
        lambda db, a: (list_customers(db, a.status, a.kind, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(customer, "show", "show one customer", lambda db, a: (get_customer(db, a.code), 0))
    p.add_argument("code")
    for verb in ("suspend", "activate", "close"):
        status = {"suspend": "suspended", "activate": "active", "close": "closed"}[verb]
        p = add_leaf(
            customer,
            verb,
            f"mark a customer {status}",
            status_handler(set_customer_status, status),
        )
        p.add_argument("code")
    p = add_leaf(
        customer,
        "position",
        "contracts, balance and credit headroom",
        lambda db, a: (customer_position(db, a.code), 0),
    )
    p.add_argument("code")
    p = add_leaf(
        customer, "stock", "stock currently on site", lambda db, a: (customer_stock(db, a.code), 0)
    )
    p.add_argument("code")

    item = add_group(groups, "item", "the rentable item catalogue")
    p = add_leaf(item, "add", "add an item", _item_add)
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--category", required=True)
    p.add_argument("--rental", required=True, help="rental price per piece, e.g. 1.85")
    p.add_argument("--replacement", required=True, help="replacement price, e.g. 24.00")
    p.add_argument("--size", default="")
    p.add_argument("--fabric", default="")
    p.add_argument("--weight-grams", type=int, default=0)
    p.add_argument("--wash-program", default="standard")
    p = add_leaf(
        item, "list", "list items", lambda db, a: (list_items(db, a.category, a.status, a.limit), 0)
    )
    p.add_argument("--category")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(item, "show", "show one item", lambda db, a: (get_item(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        item,
        "price",
        "change catalogue prices",
        lambda db, a: (
            set_item_price(
                db,
                actor_from(a),
                a.code,
                parse_cents(a.rental, "rental price") if a.rental else None,
                parse_cents(a.replacement, "replacement price") if a.replacement else None,
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--rental")
    p.add_argument("--replacement")
    p = add_leaf(
        item, "retire", "retire an item", lambda db, a: (retire_item(db, actor_from(a), a.code), 0)
    )
    p.add_argument("code")

    contract = add_group(groups, "contract", "rental contracts and par levels")
    p = add_leaf(contract, "add", "add a contract", _contract_add)
    p.add_argument("--code", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--starts", required=True)
    p.add_argument("--ends")
    p.add_argument("--weekdays", default="mon,wed,fri")
    p.add_argument("--minimum", default="0")
    p.add_argument("--site", help="customer site code this contract serves")
    p = add_leaf(
        contract,
        "list",
        "list contracts",
        lambda db, a: (list_contracts(db, a.customer, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(contract, "show", "show one contract", lambda db, a: (get_contract(db, a.code), 0))
    p.add_argument("code")
    for verb, status in (("activate", "active"), ("pause", "paused"), ("end", "ended")):
        p = add_leaf(
            contract,
            verb,
            f"mark a contract {status}",
            status_handler(set_contract_status, status),
        )
        p.add_argument("code")
    p = add_leaf(
        contract,
        "line",
        "set a par-level line (par 0 removes it)",
        lambda db, a: (
            set_contract_line(
                db,
                actor_from(a),
                a.code,
                a.item,
                a.par,
                parse_cents(a.rental, "rental price") if a.rental else None,
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--par", type=int, required=True)
    p.add_argument("--rental")
    p = add_leaf(
        contract,
        "lines",
        "list par-level lines",
        lambda db, a: (list_contract_lines(db, a.code), 0),
    )
    p.add_argument("code")

    site = add_group(groups, "site", "customer sites deliveries serve")
    p = add_leaf(
        site,
        "add",
        "add a customer site",
        lambda db, a: (
            add_site(
                db,
                actor_from(a),
                a.customer,
                a.code,
                a.name,
                address=a.address,
                access_notes=a.access_notes,
                window_start=a.window_start,
                window_end=a.window_end,
                latitude=a.latitude,
                longitude=a.longitude,
            ),
            0,
        ),
    )
    p.add_argument("--customer", required=True)
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--address", default="")
    p.add_argument("--access-notes", default="")
    p.add_argument("--window-start", default="", help="delivery window start HH:MM")
    p.add_argument("--window-end", default="", help="delivery window end HH:MM")
    p.add_argument("--latitude", type=float)
    p.add_argument("--longitude", type=float)
    p = add_leaf(
        site,
        "list",
        "list customer sites",
        lambda db, a: (list_sites(db, a.customer, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(site, "show", "show one site", lambda db, a: (get_site(db, a.customer, a.code), 0))
    p.add_argument("--customer", required=True)
    p.add_argument("code")
    for verb, status in (("close", "closed"), ("activate", "active")):
        p = add_leaf(
            site,
            verb,
            f"mark a site {status}",
            _site_status_handler(status),
        )
        p.add_argument("--customer", required=True)
        p.add_argument("code")

    contact = add_group(groups, "contact", "customer contacts by role")
    p = add_leaf(
        contact,
        "add",
        "add a contact",
        lambda db, a: (
            add_contact(
                db,
                actor_from(a),
                a.customer,
                a.name,
                role=a.role,
                email=a.email,
                phone=a.phone,
                site_code=a.site,
                primary=a.primary,
            ),
            0,
        ),
    )
    p.add_argument("--customer", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--role", default="general", help="operations, billing, housekeeping or general")
    p.add_argument("--email", default="")
    p.add_argument("--phone", default="")
    p.add_argument("--site", help="site code this contact belongs to")
    p.add_argument("--primary", action="store_true", help="make primary for the role")
    p = add_leaf(
        contact,
        "list",
        "list contacts",
        lambda db, a: (list_contacts(db, a.customer, a.role, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--role")
    p.add_argument("--status", default="active")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(
        contact,
        "primary",
        "show the primary contact for a role",
        lambda db, a: (primary_contact(db, a.customer, a.role), 0),
    )
    p.add_argument("--customer", required=True)
    p.add_argument("--role", required=True)
    p = add_leaf(
        contact,
        "set-primary",
        "make a contact primary for its role",
        lambda db, a: (set_primary_contact(db, actor_from(a), a.contact_id), 0),
    )
    p.add_argument("contact_id", type=int)
    p = add_leaf(
        contact,
        "deactivate",
        "deactivate a contact",
        lambda db, a: (deactivate_contact(db, actor_from(a), a.contact_id), 0),
    )
    p.add_argument("contact_id", type=int)
