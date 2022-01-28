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
from linenloop.cli import catalogue, operations
from linenloop.cli.common import Handler, actor_from, add_group, add_leaf, render
from linenloop.db import Database
from linenloop.errors import LinenloopError
from linenloop.money import parse_cents
from linenloop.portability import backup_database, read_import, restore_database, write_export
from linenloop.reports import (
    customer_balances,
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

    catalogue.register(groups)
    operations.register(groups)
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
