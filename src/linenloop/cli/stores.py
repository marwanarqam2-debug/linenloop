"""Stores command groups: consumables, dosing and cycle counting."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import consumables, dosing
from linenloop.cli import common as c
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _register_consumables(groups: SubParsers) -> None:
    group = c.add_group(groups, "consumable", "chemical and packaging stock")
    c.leaf(
        group,
        "add",
        "add a consumable",
        lambda db, a: (
            consumables.add_consumable(
                db,
                c.actor_from(a),
                a.code,
                a.name,
                a.category,
                unit=a.unit,
                reorder_level=a.reorder_level,
                safety_stock=a.safety_stock,
                storage_location=a.storage,
                hazard_class=a.hazard,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--name"),
        c.required("--category"),
        c.defaulted("--unit", "ml"),
        c.integer("--reorder-level", 0),
        c.integer("--safety-stock", 0),
        c.defaulted("--storage", ""),
        c.defaulted("--hazard", ""),
    )
    c.leaf(
        group,
        "list",
        "list consumables with stock on hand",
        lambda db, a: (consumables.list_consumables(db, a.category, a.plant), 0),
        "--category",
        "--plant",
    )
    c.leaf(
        group,
        "show",
        "show one consumable",
        lambda db, a: (consumables.get_consumable(db, a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "receive",
        "receive consumable stock at a total cost",
        lambda db, a: (
            consumables.receive_consumable(
                db,
                c.actor_from(a),
                a.code,
                a.quantity,
                total_cost_cents=parse_cents(a.cost, "total cost"),
                plant_code=a.plant,
                reference=a.reference,
                received_on=a.on,
            ),
            0,
        ),
        "code",
        c.integer("--quantity"),
        c.defaulted("--cost", "0"),
        "--plant",
        c.defaulted("--reference", ""),
        "--on",
    )
    c.leaf(
        group,
        "issue",
        "issue consumable stock (FIFO costed)",
        lambda db, a: (
            consumables.issue_consumable(
                db,
                c.actor_from(a),
                a.code,
                a.quantity,
                plant_code=a.plant,
                reason=a.reason,
                reference=a.reference,
            ),
            0,
        ),
        "code",
        c.integer("--quantity"),
        "--plant",
        c.defaulted("--reason", "issue"),
        c.defaulted("--reference", ""),
    )
    c.leaf(
        group,
        "adjust",
        "adjust stock by a signed delta after a count",
        lambda db, a: (
            consumables.adjust_consumable(
                db, c.actor_from(a), a.code, a.delta, plant_code=a.plant, reason=a.reason
            ),
            0,
        ),
        "code",
        c.integer("--delta"),
        "--plant",
        c.defaulted("--reason", "stocktake"),
    )
    c.leaf(
        group,
        "movements",
        "consumable movement ledger",
        lambda db, a: (consumables.list_movements(db, a.code, a.limit), 0),
        "--code",
        c.integer("--limit", 200),
    )

    def reorder(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = consumables.reorder_report(db, a.plant)
        return rows, 1 if rows else 0

    c.leaf(group, "reorder", "at or below reorder level (exit 1 when any)", reorder, "--plant")


def _register_dosing(groups: SubParsers) -> None:
    group = c.add_group(groups, "dosing", "chemical dosing per wash program")
    c.leaf(
        group,
        "rule",
        "set a dosing rule for a program and consumable",
        lambda db, a: (
            dosing.set_dosing_rule(
                db,
                c.actor_from(a),
                a.program,
                a.consumable,
                a.quantity_per_kg,
                a.minimum,
            ),
            0,
        ),
        c.required("--program"),
        c.required("--consumable"),
        c.integer("--quantity-per-kg"),
        c.integer("--minimum", 0),
    )
    c.leaf(
        group,
        "rules",
        "list dosing rules",
        lambda db, a: (dosing.dosing_rules(db, a.program), 0),
        "--program",
    )
    c.leaf(
        group,
        "plan",
        "what dosing a batch would consume",
        lambda db, a: (dosing.batch_dose_plan(db, a.batch), 0),
        "batch",
    )
    c.leaf(
        group,
        "dose",
        "dose a batch, issuing chemicals at FIFO cost",
        lambda db, a: (dosing.dose_batch(db, c.actor_from(a), a.batch), 0),
        "batch",
    )

    def forecast(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = dosing.forecast_usage(db)
        return rows, 1 if any(int(row["shortfall"]) > 0 for row in rows) else 0

    c.leaf(group, "forecast", "chemical demand from queued batches", forecast)


def register(groups: SubParsers) -> None:
    _register_consumables(groups)
    _register_dosing(groups)
