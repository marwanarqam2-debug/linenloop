"""Report, audit and data command groups, plus top-level system commands."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import error_tracking
from linenloop.cli.common import actor_from, add_group, add_leaf
from linenloop.db import Database
from linenloop.health import health_report, quick_health
from linenloop.metrics import metrics_text
from linenloop.plant_reports import (
    machine_cycles,
    plant_capacity,
    repair_yield,
    stock_ageing,
    transfer_performance,
)
from linenloop.portability import backup_database, read_import, restore_database, write_export
from linenloop.reports import (
    contracts_expiring,
    customer_balances,
    customer_statement,
    delivery_variance,
    item_loss_rates,
    list_audit,
    open_charges,
    par_shortages,
    revenue_by_customer,
    route_day_summary,
    stock_value,
    vehicle_utilisation,
    wash_backlog,
    wash_throughput,
)

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _report_shortages(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    rows = par_shortages(db)
    return rows, 1 if rows else 0


def _period_leaf(report: SubParsers, name: str, help_text: str, func: Any) -> None:
    """Register a report leaf taking --period-start/--period-end."""
    parser = add_leaf(
        report, name, help_text, lambda db, a: (func(db, a.period_start, a.period_end), 0)
    )
    parser.add_argument("--period-start", required=True)
    parser.add_argument("--period-end", required=True)


def register_reports(groups: SubParsers) -> None:
    report = add_group(groups, "report", "operational reports")
    add_leaf(report, "par-shortages", "sites below par level", _report_shortages)
    add_leaf(
        report,
        "customer-balances",
        "outstanding and overdue by customer",
        lambda db, a: (customer_balances(db), 0),
    )
    _period_leaf(report, "revenue", "invoiced revenue by customer", revenue_by_customer)
    _period_leaf(report, "delivery-variance", "planned versus actual by item", delivery_variance)
    add_leaf(
        report,
        "wash-throughput",
        "batches by program and status",
        lambda db, a: (wash_throughput(db), 0),
    )
    add_leaf(report, "stock-value", "replacement value by pool", lambda db, a: (stock_value(db), 0))
    add_leaf(
        report,
        "open-charges",
        "pending and disputed loss/damage charges",
        lambda db, a: (open_charges(db), 0),
    )
    p = add_leaf(
        report,
        "route-day",
        "routes and planned pieces for one day",
        lambda db, a: (route_day_summary(db, a.on), 0),
    )
    p.add_argument("--on", required=True)
    p = add_leaf(
        report,
        "statement",
        "customer ledger for a period",
        lambda db, a: (customer_statement(db, a.customer, a.period_start, a.period_end), 0),
    )
    p.add_argument("--customer", required=True)
    p.add_argument("--period-start", required=True)
    p.add_argument("--period-end", required=True)
    _period_leaf(report, "loss-rates", "collection shortfall and damage by item", item_loss_rates)
    add_leaf(report, "wash-backlog", "unfinished wash work", lambda db, a: (wash_backlog(db), 0))
    p = add_leaf(
        report,
        "contracts-expiring",
        "active contracts ending soon",
        lambda db, a: (contracts_expiring(db, a.on, a.within_days), 0),
    )
    p.add_argument("--on", required=True)
    p.add_argument("--within-days", type=int, default=90)
    _period_leaf(
        report, "vehicle-utilisation", "routes and pieces per vehicle", vehicle_utilisation
    )
    _period_leaf(
        report, "plant-capacity", "washed weight vs declared plant capacity", plant_capacity
    )
    _period_leaf(report, "transfer-performance", "transfer outcomes by lane", transfer_performance)
    _period_leaf(report, "repair-yield", "inspection outcomes by item", repair_yield)
    _period_leaf(report, "machine-cycles", "batches and load factor per machine", machine_cycles)
    add_leaf(
        report,
        "stock-ageing",
        "repair/transit/wash pools by last movement",
        lambda db, a: (stock_ageing(db), 0),
    )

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


def _init(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return {"database": str(db.path), "schema_version": db.migrate()}, 0


def _doctor(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    report = health_report(db)
    return report, 0 if report["status"] == "ok" else 1


def _health(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    report = quick_health(db)
    return report, 0 if report["status"] == "ok" else 1


def register_top(groups: SubParsers) -> None:
    """Top-level commands that belong to no group: init, doctor, health."""
    add_leaf(groups, "init", "create or migrate the database", _init)
    add_leaf(groups, "doctor", "deep database checks and record counts", _doctor)
    add_leaf(groups, "health", "quick liveness probe for healthchecks", _health)
    add_leaf(
        groups,
        "metrics",
        "operational metrics in Prometheus text format",
        lambda db, a: (metrics_text(db), 0),
    )
    errors = add_group(groups, "errors", "internal error events")
    add_leaf(
        errors,
        "list",
        "list recorded internal errors",
        lambda db, a: (error_tracking.list_error_events(db, a.status), 0),
    ).add_argument("--status", default="open")
    add_leaf(
        errors,
        "resolve",
        "mark an error event resolved",
        lambda db, a: (error_tracking.resolve_error_event(db, actor_from(a), a.event_id), 0),
    ).add_argument("event_id", type=int)
