"""Repair and machine command groups: the bench and the wash floor."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import machines, maintenance, repairs
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _register_repairs(groups: SubParsers) -> None:
    repair = c.add_group(groups, "repair", "repair orders for the repair pool")
    c.leaf(
        repair,
        "create",
        "open a repair order",
        lambda db, a: (
            repairs.create_repair_order(
                db,
                c.actor_from(a),
                a.code,
                plant_code=a.plant,
                opened_on=a.opened_on,
                labour_rate_cents_per_hour=parse_cents(a.labour_rate, "labour rate"),
                notes=a.notes,
            ),
            0,
        ),
        c.required("--code"),
        "--plant",
        "--opened-on",
        ("--labour-rate", {"default": "0", "help": "hourly labour rate, e.g. 30.00"}),
        c.defaulted("--notes", ""),
    )
    c.leaf(
        repair,
        "line",
        "reserve repair-pool pieces on an order",
        lambda db, a: (repairs.add_repair_line(db, c.actor_from(a), a.code, a.item, a.quantity), 0),
        "code",
        c.required("--item"),
        c.integer("--quantity"),
    )
    c.leaf(
        repair,
        "list",
        "list repair orders",
        lambda db, a: (repairs.list_repair_orders(db, a.status, a.plant, a.limit), 0),
        "--status",
        "--plant",
        c.integer("--limit", 500),
    )
    c.leaf(
        repair,
        "show",
        "show one repair order",
        lambda db, a: (repairs.get_repair_order(db, a.code), 0),
        "code",
    )
    c.leaf(
        repair,
        "lines",
        "list lines with costing",
        lambda db, a: (repairs.list_repair_lines(db, a.code), 0),
        "code",
    )
    c.leaf(
        repair,
        "inspect",
        "sort pieces into repairable, condemned, return-as-is",
        lambda db, a: (
            repairs.inspect_repair_line(
                db, c.actor_from(a), a.code, a.item, a.repairable, a.condemned, a.return_as_is
            ),
            0,
        ),
        "code",
        c.required("--item"),
        c.integer("--repairable", 0),
        c.integer("--condemned", 0),
        c.integer("--return-as-is", 0),
    )
    c.register_code_verbs(
        repair,
        "repair order",
        (
            ("start", repairs.start_repair),
            ("complete", repairs.complete_repair_order),
            ("cancel", repairs.cancel_repair_order),
        ),
    )
    c.leaf(
        repair,
        "work",
        "record bench labour, parts and finished pieces",
        lambda db, a: (
            repairs.record_repair_work(
                db,
                c.actor_from(a),
                a.code,
                a.item,
                labour_minutes=a.labour_minutes,
                parts_cents=parse_cents(a.parts, "parts cost"),
                repaired=a.repaired,
            ),
            0,
        ),
        "code",
        c.required("--item"),
        c.integer("--labour-minutes", 0),
        c.defaulted("--parts", "0"),
        c.integer("--repaired", 0),
    )

    def backlog(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = repairs.repair_backlog(db, a.plant)
        return rows, 1 if rows else 0

    c.leaf(repair, "backlog", "repair-pool pieces, reserved vs unassigned", backlog, "--plant")
    c.leaf(
        repair,
        "costs",
        "completed repair cost by plant and item",
        lambda db, a: (repairs.repair_cost_summary(db, a.period_start, a.period_end), 0),
        c.required("--period-start"),
        c.required("--period-end"),
    )


def _register_machines(groups: SubParsers) -> None:
    machine = c.add_group(groups, "machine", "washers, dryers and their upkeep")
    c.leaf(
        machine,
        "add",
        "register a machine at a plant",
        lambda db, a: (
            machines.add_machine(
                db,
                c.actor_from(a),
                a.code,
                a.plant,
                a.name,
                a.kind,
                a.capacity_grams,
                a.programs,
                a.installed_on,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--plant"),
        c.required("--name"),
        c.required("--kind"),
        c.integer("--capacity-grams"),
        ("--programs", {"default": "standard", "help": "comma-separated wash programs"}),
        "--installed-on",
    )
    c.leaf(
        machine,
        "list",
        "list machines",
        lambda db, a: (machines.list_machines(db, a.plant, a.status, a.kind, a.limit), 0),
        "--plant",
        "--status",
        "--kind",
        c.integer("--limit", 500),
    )
    c.leaf(
        machine,
        "show",
        "show one machine",
        lambda db, a: (machines.get_machine(db, a.code), 0),
        "code",
    )
    c.register_status_verbs(
        machine,
        "machine",
        (("activate", "active"), ("maintenance", "maintenance"), ("retire", "retired")),
        machines.set_machine_status,
    )
    c.leaf(
        machine,
        "schedule",
        "add a maintenance schedule (days and/or cycles)",
        lambda db, a: (
            maintenance.add_maintenance_schedule(
                db,
                c.actor_from(a),
                a.code,
                a.name,
                a.interval_days,
                a.interval_cycles,
                a.last_done_on,
            ),
            0,
        ),
        "code",
        c.required("--name"),
        ("--interval-days", {"type": int}),
        ("--interval-cycles", {"type": int}),
        "--last-done-on",
    )
    c.leaf(
        machine,
        "schedules",
        "list a machine's schedules",
        lambda db, a: (maintenance.list_maintenance_schedules(db, a.code), 0),
        "code",
    )

    def due(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = maintenance.due_maintenance(db, a.as_of, a.plant)
        return rows, 1 if rows else 0

    c.leaf(
        machine, "due", "maintenance due by date or cycles", due, c.required("--as-of"), "--plant"
    )
    c.leaf(
        machine,
        "downtime",
        "record downtime (open-ended if no end given)",
        lambda db, a: (
            maintenance.record_downtime(
                db,
                c.actor_from(a),
                a.code,
                a.kind,
                a.started_at,
                a.ended_at,
                parse_cents(a.cost, "cost"),
                a.schedule,
                a.notes,
            ),
            0,
        ),
        "code",
        c.required("--kind"),
        ("--started-at", {"required": True, "help": "ISO datetime, e.g. 2027-02-01T08:00"}),
        "--ended-at",
        c.defaulted("--cost", "0"),
        ("--schedule", {"help": "schedule this event satisfies"}),
        c.defaulted("--notes", ""),
    )
    c.leaf(
        machine,
        "close-downtime",
        "close open downtime and return to service",
        lambda db, a: (
            maintenance.close_downtime(
                db,
                c.actor_from(a),
                a.code,
                a.ended_at,
                parse_cents(a.cost, "cost") if a.cost else None,
            ),
            0,
        ),
        "code",
        c.required("--ended-at"),
        "--cost",
    )
    c.leaf(
        machine,
        "events",
        "list downtime events",
        lambda db, a: (maintenance.list_downtime(db, a.machine, a.limit), 0),
        "--machine",
        c.integer("--limit", 500),
    )
    c.leaf(
        machine,
        "availability",
        "downtime and availability per machine",
        lambda db, a: (maintenance.downtime_summary(db, a.period_start, a.period_end, a.plant), 0),
        c.required("--period-start"),
        c.required("--period-end"),
        "--plant",
    )


def register(groups: SubParsers) -> None:
    _register_repairs(groups)
    _register_machines(groups)
