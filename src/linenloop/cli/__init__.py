"""Command-line interface: parse, call the domain, format. Nothing else.

Handlers are thin by design -- every rule lives in a domain module so the
same behaviour is testable without a terminal. Output is text by default
and JSON with ``--json``. Exit codes follow the contract in
:mod:`linenloop.errors`: 0 answered, 1 negative/partial, 2 unusable input.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from typing import Any

from linenloop import __version__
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
from linenloop.cli.common import (
    Handler,
    actor_from,
    add_group,
    add_leaf,
    code_handler,
    parse_quantities,
    render,
    status_handler,
)
from linenloop.contracts import (
    add_contract,
    get_contract,
    list_contract_lines,
    list_contracts,
    set_contract_line,
    set_contract_status,
)
from linenloop.customers import (
    add_customer,
    get_customer,
    list_customers,
    set_customer_status,
)
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    cancel_delivery,
    complete_delivery,
    dispatch_delivery,
    get_delivery,
    list_deliveries,
    list_delivery_lines,
    pick_delivery,
    plan_delivery,
)
from linenloop.errors import LinenloopError
from linenloop.inventory import (
    adjust_stock,
    customer_stock,
    list_movements,
    move_stock,
    receive_stock,
    stock_summary,
)
from linenloop.items import add_item, get_item, list_items, retire_item, set_item_price
from linenloop.laundry import (
    add_batch_line,
    advance_batch,
    create_batch,
    fail_batch,
    get_batch,
    list_batch_lines,
    list_batches,
)
from linenloop.money import parse_cents
from linenloop.portability import backup_database, read_import, restore_database, write_export
from linenloop.reports import (
    customer_balances,
    customer_position,
    delivery_variance,
    list_audit,
    par_shortages,
    revenue_by_customer,
    stock_value,
    wash_throughput,
)

# --- handlers ---------------------------------------------------------------


def _init(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return {"database": str(db.path), "schema_version": db.migrate()}, 0


def _doctor(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    integrity = db.query_one("PRAGMA integrity_check")
    ok = integrity is not None and next(iter(integrity.values())) == "ok"
    counts = {}
    for table in ("customers", "items", "contracts", "deliveries", "invoices"):
        row = db.query_one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
        counts[table] = int(row["n"]) if row else 0
    return {"integrity": "ok" if ok else "FAILED", "counts": counts}, 0 if ok else 1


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
    ), 0


def _delivery_complete(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return complete_delivery(
        db,
        actor_from(args),
        args.code,
        delivered=parse_quantities(args.delivered, "delivered"),
        collected=parse_quantities(args.collected, "collected"),
    ), 0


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


def _report_shortages(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    rows = par_shortages(db)
    return rows, 1 if rows else 0


def _mark_overdue(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    rows = mark_overdue(db, actor_from(args), args.as_of)
    return rows, 1 if rows else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linenloop",
        description="Operations CLI for industrial linen rental and commercial laundry",
    )
    parser.add_argument("--version", action="version", version=f"linenloop {__version__}")
    parser.add_argument(
        "--db",
        default=os.environ.get("LINENLOOP_DB", "linenloop.db"),
        help="SQLite database path (default: %(default)s)",
    )
    parser.add_argument(
        "--actor", default="", help="who is making this change (recorded in the audit trail)"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    groups = parser.add_subparsers(dest="group", required=True)

    add_leaf(groups, "init", "create or migrate the database", _init)
    add_leaf(groups, "doctor", "check database integrity and record counts", _doctor)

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

    stock = add_group(groups, "stock", "stock pools and movements")
    p = add_leaf(
        stock,
        "receive",
        "receive new stock into the plant",
        lambda db, a: (receive_stock(db, actor_from(a), a.item, a.quantity, a.reason), 0),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--reason", default="purchase")
    p = add_leaf(
        stock,
        "move",
        "move stock between pools",
        lambda db, a: (
            move_stock(
                db, actor_from(a), a.item, a.source, a.target, a.quantity, a.customer, a.reason
            ),
            0,
        ),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--to", dest="target", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--customer")
    p.add_argument("--reason", default="move")
    p = add_leaf(
        stock,
        "adjust",
        "correct a pool after a count",
        lambda db, a: (
            adjust_stock(db, actor_from(a), a.item, a.location, a.delta, a.customer, a.reason),
            0,
        ),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--location", required=True)
    p.add_argument("--delta", type=int, required=True)
    p.add_argument("--customer")
    p.add_argument("--reason", default="stocktake")
    p = add_leaf(
        stock, "summary", "stock totals by pool", lambda db, a: (stock_summary(db, a.item), 0)
    )
    p.add_argument("--item")
    p = add_leaf(
        stock,
        "movements",
        "recent stock movements",
        lambda db, a: (list_movements(db, a.item, a.limit), 0),
    )
    p.add_argument("--item")
    p.add_argument("--limit", type=int, default=100)

    delivery = add_group(groups, "delivery", "deliveries and collections")
    p = add_leaf(
        delivery,
        "plan",
        "plan a delivery",
        lambda db, a: (
            plan_delivery(
                db, actor_from(a), a.code, a.contract, a.on, a.route, a.driver, a.allow_off_day
            ),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--contract", required=True)
    p.add_argument("--on", required=True, help="scheduled date YYYY-MM-DD")
    p.add_argument("--route", default="")
    p.add_argument("--driver", default="")
    p.add_argument("--allow-off-day", action="store_true")
    p = add_leaf(
        delivery,
        "line",
        "add a deliver/collect line",
        lambda db, a: (add_delivery_line(db, actor_from(a), a.code, a.item, a.kind, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--kind", required=True, choices=("deliver", "collect"))
    p.add_argument("--quantity", type=int, required=True)
    p = add_leaf(
        delivery,
        "list",
        "list deliveries",
        lambda db, a: (list_deliveries(db, a.status, a.contract, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--contract")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(delivery, "show", "show one delivery", lambda db, a: (get_delivery(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        delivery, "lines", "list delivery lines", lambda db, a: (list_delivery_lines(db, a.code), 0)
    )
    p.add_argument("code")
    for verb, fn in (
        ("pick", pick_delivery),
        ("dispatch", dispatch_delivery),
        ("cancel", cancel_delivery),
    ):
        p = add_leaf(delivery, verb, f"{verb} a delivery", code_handler(fn))
        p.add_argument("code")
    p = add_leaf(delivery, "complete", "complete with actual quantities", _delivery_complete)
    p.add_argument("code")
    p.add_argument("--delivered", help="actuals as ITEM=qty,ITEM=qty")
    p.add_argument("--collected", help="actuals as ITEM=qty,ITEM=qty")

    wash = add_group(groups, "wash", "wash batches")
    p = add_leaf(
        wash,
        "create",
        "create a wash batch",
        lambda db, a: (
            create_batch(db, actor_from(a), a.code, a.program, a.capacity_grams, a.machine),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--program", required=True)
    p.add_argument("--capacity-grams", type=int, required=True)
    p.add_argument("--machine", default="")
    p = add_leaf(
        wash,
        "line",
        "add pieces to a queued batch",
        lambda db, a: (add_batch_line(db, actor_from(a), a.code, a.item, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p = add_leaf(
        wash,
        "list",
        "list wash batches",
        lambda db, a: (list_batches(db, a.status, a.program, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--program")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(wash, "show", "show one batch", lambda db, a: (get_batch(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(wash, "lines", "list batch lines", lambda db, a: (list_batch_lines(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        wash,
        "advance",
        "advance a batch one stage",
        lambda db, a: (advance_batch(db, actor_from(a), a.code), 0),
    )
    p.add_argument("code")
    p = add_leaf(
        wash,
        "fail",
        "fail a batch to repair",
        lambda db, a: (fail_batch(db, actor_from(a), a.code, a.reason), 0),
    )
    p.add_argument("code")
    p.add_argument("--reason", default="failed inspection")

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

    report = add_group(groups, "report", "operational reports")
    add_leaf(report, "par-shortages", "sites below par level", _report_shortages)
    add_leaf(
        report,
        "customer-balances",
        "outstanding and overdue by customer",
        lambda db, a: (customer_balances(db), 0),
    )
    p = add_leaf(
        report,
        "revenue",
        "invoiced revenue by customer",
        lambda db, a: (revenue_by_customer(db, a.period_start, a.period_end), 0),
    )
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    p = add_leaf(
        report,
        "delivery-variance",
        "planned versus actual by item",
        lambda db, a: (delivery_variance(db, a.period_start, a.period_end), 0),
    )
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    add_leaf(
        report,
        "wash-throughput",
        "batches by program and status",
        lambda db, a: (wash_throughput(db), 0),
    )
    add_leaf(report, "stock-value", "replacement value by pool", lambda db, a: (stock_value(db), 0))

    audit = add_group(groups, "audit", "the audit trail")
    p = add_leaf(
        audit,
        "list",
        "list audit entries",
        lambda db, a: (list_audit(db, a.entity, a.actor_filter, a.limit), 0),
    )
    p.add_argument("--entity")
    p.add_argument("--actor-filter", dest="actor_filter")
    p.add_argument("--limit", type=int, default=100)

    data = add_group(groups, "data", "import, export, backup, restore")
    p = add_leaf(
        data,
        "export",
        "export a JSON snapshot",
        lambda db, a: ({"exported_to": str(write_export(db, a.path))}, 0),
    )
    p.add_argument("path")
    p = add_leaf(
        data,
        "import",
        "import a JSON snapshot",
        lambda db, a: (read_import(db, actor_from(a), a.path), 0),
    )
    p.add_argument("path")
    p = add_leaf(
        data,
        "backup",
        "back up the database file",
        lambda db, a: ({"backup": str(backup_database(db, a.path))}, 0),
    )
    p.add_argument("path")
    p = add_leaf(
        data,
        "restore",
        "restore a backup over the --db file",
        lambda db, a: ({"restored_to": str(restore_database(a.path, db.path))}, 0),
    )
    p.add_argument("path")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Handler = args.handler
    db: Database | None = None
    try:
        db = Database(args.db)
        db.migrate()
        value, status = handler(db, args)
    except LinenloopError as exc:
        if args.json:
            print(json.dumps({"error": exc.code, "message": exc.message}), file=sys.stderr)
        else:
            print(f"error[{exc.code}]: {exc.message}", file=sys.stderr)
        return exc.exit_status
    finally:
        if db is not None:
            db.close()
    render(value, args.json)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
