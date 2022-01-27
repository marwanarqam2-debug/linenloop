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
from collections.abc import Callable, Sequence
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
from linenloop.db import Database, Row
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
from linenloop.errors import LinenloopError, ValidationError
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
from linenloop.money import format_cents, parse_cents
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

Handler = Callable[[Database, argparse.Namespace], tuple[Any, int]]


def _render(value: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(value, indent=2, sort_keys=True, default=str))
        return
    if isinstance(value, list):
        if not value:
            print("(none)")
            return
        for row in value:
            print(_render_row(row))
        return
    if isinstance(value, dict):
        print(_render_row(value))
        return
    print(value)


def _render_row(row: dict[str, Any]) -> str:
    parts = []
    for key, value in row.items():
        if value is None:
            shown = "-"
        elif key.endswith("_cents") and isinstance(value, int):
            shown = format_cents(value)
        else:
            shown = str(value)
        parts.append(f"{key}={shown}")
    return "  ".join(parts)


def _parse_quantities(text: str | None, field: str) -> dict[str, int]:
    result: dict[str, int] = {}
    if not text:
        return result
    for part in text.split(","):
        if "=" not in part:
            raise ValidationError(f"{field} entries look like ITEM=qty: {part!r}")
        code, _, quantity = part.partition("=")
        try:
            result[code.strip()] = int(quantity.strip())
        except ValueError:
            raise ValidationError(f"{field} quantity is not a number: {part!r}") from None
    return result


def _actor(args: argparse.Namespace) -> str:
    return str(args.actor or os.environ.get("LINENLOOP_ACTOR", ""))


def _status_handler(fn: Callable[[Database, str, str, str], Row], status: str) -> Handler:
    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return fn(db, _actor(args), str(args.code), status), 0

    return handle


def _delivery_handler(fn: Callable[[Database, str, str], Row]) -> Handler:
    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return fn(db, _actor(args), str(args.code)), 0

    return handle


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
        _actor(args),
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
        _actor(args),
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
        _actor(args),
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
        _actor(args),
        args.code,
        delivered=_parse_quantities(args.delivered, "delivered"),
        collected=_parse_quantities(args.collected, "collected"),
    ), 0


def _invoice_generate(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return generate_invoice(
        db,
        _actor(args),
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
    rows = mark_overdue(db, _actor(args), args.as_of)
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

    def group(name: str, help_text: str) -> argparse._SubParsersAction[Any]:
        return groups.add_parser(name, help=help_text).add_subparsers(dest="command", required=True)

    def leaf(
        sub: argparse._SubParsersAction[Any], name: str, help_text: str, handler: Handler
    ) -> argparse.ArgumentParser:
        child: argparse.ArgumentParser = sub.add_parser(name, help=help_text)
        child.set_defaults(handler=handler)
        return child

    leaf(groups, "init", "create or migrate the database", _init)
    leaf(groups, "doctor", "check database integrity and record counts", _doctor)

    customer = group("customer", "customers that rent linen")
    p = leaf(customer, "add", "add a customer", _customer_add)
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
    p = leaf(
        customer,
        "list",
        "list customers",
        lambda db, a: (list_customers(db, a.status, a.kind, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--kind")
    p.add_argument("--limit", type=int, default=500)
    p = leaf(customer, "show", "show one customer", lambda db, a: (get_customer(db, a.code), 0))
    p.add_argument("code")
    for verb in ("suspend", "activate", "close"):
        status = {"suspend": "suspended", "activate": "active", "close": "closed"}[verb]
        p = leaf(
            customer,
            verb,
            f"mark a customer {status}",
            _status_handler(set_customer_status, status),
        )
        p.add_argument("code")
    p = leaf(
        customer,
        "position",
        "contracts, balance and credit headroom",
        lambda db, a: (customer_position(db, a.code), 0),
    )
    p.add_argument("code")
    p = leaf(
        customer, "stock", "stock currently on site", lambda db, a: (customer_stock(db, a.code), 0)
    )
    p.add_argument("code")

    item = group("item", "the rentable item catalogue")
    p = leaf(item, "add", "add an item", _item_add)
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--category", required=True)
    p.add_argument("--rental", required=True, help="rental price per piece, e.g. 1.85")
    p.add_argument("--replacement", required=True, help="replacement price, e.g. 24.00")
    p.add_argument("--size", default="")
    p.add_argument("--fabric", default="")
    p.add_argument("--weight-grams", type=int, default=0)
    p.add_argument("--wash-program", default="standard")
    p = leaf(
        item, "list", "list items", lambda db, a: (list_items(db, a.category, a.status, a.limit), 0)
    )
    p.add_argument("--category")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = leaf(item, "show", "show one item", lambda db, a: (get_item(db, a.code), 0))
    p.add_argument("code")
    p = leaf(
        item,
        "price",
        "change catalogue prices",
        lambda db, a: (
            set_item_price(
                db,
                _actor(a),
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
    p = leaf(
        item, "retire", "retire an item", lambda db, a: (retire_item(db, _actor(a), a.code), 0)
    )
    p.add_argument("code")

    contract = group("contract", "rental contracts and par levels")
    p = leaf(contract, "add", "add a contract", _contract_add)
    p.add_argument("--code", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--starts", required=True)
    p.add_argument("--ends")
    p.add_argument("--weekdays", default="mon,wed,fri")
    p.add_argument("--minimum", default="0")
    p = leaf(
        contract,
        "list",
        "list contracts",
        lambda db, a: (list_contracts(db, a.customer, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = leaf(contract, "show", "show one contract", lambda db, a: (get_contract(db, a.code), 0))
    p.add_argument("code")
    for verb, status in (("activate", "active"), ("pause", "paused"), ("end", "ended")):
        p = leaf(
            contract,
            verb,
            f"mark a contract {status}",
            _status_handler(set_contract_status, status),
        )
        p.add_argument("code")
    p = leaf(
        contract,
        "line",
        "set a par-level line (par 0 removes it)",
        lambda db, a: (
            set_contract_line(
                db,
                _actor(a),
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
    p = leaf(
        contract,
        "lines",
        "list par-level lines",
        lambda db, a: (list_contract_lines(db, a.code), 0),
    )
    p.add_argument("code")

    stock = group("stock", "stock pools and movements")
    p = leaf(
        stock,
        "receive",
        "receive new stock into the plant",
        lambda db, a: (receive_stock(db, _actor(a), a.item, a.quantity, a.reason), 0),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--reason", default="purchase")
    p = leaf(
        stock,
        "move",
        "move stock between pools",
        lambda db, a: (
            move_stock(db, _actor(a), a.item, a.source, a.target, a.quantity, a.customer, a.reason),
            0,
        ),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--to", dest="target", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--customer")
    p.add_argument("--reason", default="move")
    p = leaf(
        stock,
        "adjust",
        "correct a pool after a count",
        lambda db, a: (
            adjust_stock(db, _actor(a), a.item, a.location, a.delta, a.customer, a.reason),
            0,
        ),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--location", required=True)
    p.add_argument("--delta", type=int, required=True)
    p.add_argument("--customer")
    p.add_argument("--reason", default="stocktake")
    p = leaf(stock, "summary", "stock totals by pool", lambda db, a: (stock_summary(db, a.item), 0))
    p.add_argument("--item")
    p = leaf(
        stock,
        "movements",
        "recent stock movements",
        lambda db, a: (list_movements(db, a.item, a.limit), 0),
    )
    p.add_argument("--item")
    p.add_argument("--limit", type=int, default=100)

    delivery = group("delivery", "deliveries and collections")
    p = leaf(
        delivery,
        "plan",
        "plan a delivery",
        lambda db, a: (
            plan_delivery(
                db, _actor(a), a.code, a.contract, a.on, a.route, a.driver, a.allow_off_day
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
    p = leaf(
        delivery,
        "line",
        "add a deliver/collect line",
        lambda db, a: (add_delivery_line(db, _actor(a), a.code, a.item, a.kind, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--kind", required=True, choices=("deliver", "collect"))
    p.add_argument("--quantity", type=int, required=True)
    p = leaf(
        delivery,
        "list",
        "list deliveries",
        lambda db, a: (list_deliveries(db, a.status, a.contract, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--contract")
    p.add_argument("--limit", type=int, default=500)
    p = leaf(delivery, "show", "show one delivery", lambda db, a: (get_delivery(db, a.code), 0))
    p.add_argument("code")
    p = leaf(
        delivery, "lines", "list delivery lines", lambda db, a: (list_delivery_lines(db, a.code), 0)
    )
    p.add_argument("code")
    for verb, fn in (
        ("pick", pick_delivery),
        ("dispatch", dispatch_delivery),
        ("cancel", cancel_delivery),
    ):
        p = leaf(delivery, verb, f"{verb} a delivery", _delivery_handler(fn))
        p.add_argument("code")
    p = leaf(delivery, "complete", "complete with actual quantities", _delivery_complete)
    p.add_argument("code")
    p.add_argument("--delivered", help="actuals as ITEM=qty,ITEM=qty")
    p.add_argument("--collected", help="actuals as ITEM=qty,ITEM=qty")

    wash = group("wash", "wash batches")
    p = leaf(
        wash,
        "create",
        "create a wash batch",
        lambda db, a: (
            create_batch(db, _actor(a), a.code, a.program, a.capacity_grams, a.machine),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--program", required=True)
    p.add_argument("--capacity-grams", type=int, required=True)
    p.add_argument("--machine", default="")
    p = leaf(
        wash,
        "line",
        "add pieces to a queued batch",
        lambda db, a: (add_batch_line(db, _actor(a), a.code, a.item, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p = leaf(
        wash,
        "list",
        "list wash batches",
        lambda db, a: (list_batches(db, a.status, a.program, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--program")
    p.add_argument("--limit", type=int, default=500)
    p = leaf(wash, "show", "show one batch", lambda db, a: (get_batch(db, a.code), 0))
    p.add_argument("code")
    p = leaf(wash, "lines", "list batch lines", lambda db, a: (list_batch_lines(db, a.code), 0))
    p.add_argument("code")
    p = leaf(
        wash,
        "advance",
        "advance a batch one stage",
        lambda db, a: (advance_batch(db, _actor(a), a.code), 0),
    )
    p.add_argument("code")
    p = leaf(
        wash,
        "fail",
        "fail a batch to repair",
        lambda db, a: (fail_batch(db, _actor(a), a.code, a.reason), 0),
    )
    p.add_argument("code")
    p.add_argument("--reason", default="failed inspection")

    invoice = group("invoice", "invoicing and payments")
    p = leaf(invoice, "generate", "generate from delivered quantities", _invoice_generate)
    p.add_argument("--code", required=True)
    p.add_argument("--customer", required=True)
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    p.add_argument("--tax-bps", type=int, default=0, help="tax rate in basis points")
    p = leaf(
        invoice,
        "line",
        "add a manual line to a draft",
        lambda db, a: (
            add_invoice_line(
                db,
                _actor(a),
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
    p = leaf(
        invoice,
        "list",
        "list invoices",
        lambda db, a: (list_invoices(db, a.customer, a.status, a.limit), 0),
    )
    p.add_argument("--customer")
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = leaf(invoice, "show", "show one invoice", lambda db, a: (get_invoice(db, a.code), 0))
    p.add_argument("code")
    p = leaf(
        invoice, "lines", "list invoice lines", lambda db, a: (list_invoice_lines(db, a.code), 0)
    )
    p.add_argument("code")
    p = leaf(
        invoice,
        "issue",
        "issue a draft invoice",
        lambda db, a: (issue_invoice(db, _actor(a), a.code, a.on), 0),
    )
    p.add_argument("code")
    p.add_argument("--on", required=True)
    p = leaf(
        invoice,
        "pay",
        "record a payment",
        lambda db, a: (
            record_payment(
                db,
                _actor(a),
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
    p = leaf(
        invoice,
        "void",
        "void an unpaid invoice",
        lambda db, a: (void_invoice(db, _actor(a), a.code), 0),
    )
    p.add_argument("code")
    p = leaf(invoice, "mark-overdue", "flip past-due invoices to overdue", _mark_overdue)
    p.add_argument("--as-of", required=True)

    report = group("report", "operational reports")
    leaf(report, "par-shortages", "sites below par level", _report_shortages)
    leaf(
        report,
        "customer-balances",
        "outstanding and overdue by customer",
        lambda db, a: (customer_balances(db), 0),
    )
    p = leaf(
        report,
        "revenue",
        "invoiced revenue by customer",
        lambda db, a: (revenue_by_customer(db, a.period_start, a.period_end), 0),
    )
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    p = leaf(
        report,
        "delivery-variance",
        "planned versus actual by item",
        lambda db, a: (delivery_variance(db, a.period_start, a.period_end), 0),
    )
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    leaf(
        report,
        "wash-throughput",
        "batches by program and status",
        lambda db, a: (wash_throughput(db), 0),
    )
    leaf(report, "stock-value", "replacement value by pool", lambda db, a: (stock_value(db), 0))

    audit = group("audit", "the audit trail")
    p = leaf(
        audit,
        "list",
        "list audit entries",
        lambda db, a: (list_audit(db, a.entity, a.actor_filter, a.limit), 0),
    )
    p.add_argument("--entity")
    p.add_argument("--actor-filter", dest="actor_filter")
    p.add_argument("--limit", type=int, default=100)

    data = group("data", "import, export, backup, restore")
    p = leaf(
        data,
        "export",
        "export a JSON snapshot",
        lambda db, a: ({"exported_to": str(write_export(db, a.path))}, 0),
    )
    p.add_argument("path")
    p = leaf(
        data,
        "import",
        "import a JSON snapshot",
        lambda db, a: (read_import(db, _actor(a), a.path), 0),
    )
    p.add_argument("path")
    p = leaf(
        data,
        "backup",
        "back up the database file",
        lambda db, a: ({"backup": str(backup_database(db, a.path))}, 0),
    )
    p.add_argument("path")
    p = leaf(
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
    _render(value, args.json)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
