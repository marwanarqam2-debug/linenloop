"""Stores command groups: consumables, dosing and cycle counting."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import consumables, cycle_counting, dosing, inventory_planning, valuation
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
    c.show_leaf(group, "consumable", consumables.get_consumable)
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
    c.leaf(
        group,
        "suggest",
        "purchase suggestions from reorder points",
        lambda db, a: (inventory_planning.purchase_suggestions(db, a.plant, a.service_level), 0),
        "--plant",
        c.integer("--service-level", 95),
    )
    c.leaf(
        group,
        "draft-orders",
        "draft purchase orders from suggestions",
        lambda db, a: (
            inventory_planning.draft_suggested_orders(db, c.actor_from(a), a.prefix, a.plant),
            0,
        ),
        c.required("--prefix"),
        "--plant",
    )
    c.leaf(
        group,
        "usage",
        "daily usage mean and spread for a consumable",
        lambda db, a: (inventory_planning.usage_stats(db, a.code, a.days), 0),
        "code",
        c.integer("--days", 90),
    )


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
    _register_counting(groups)


def _register_counting(groups: SubParsers) -> None:
    group = c.add_group(groups, "count", "ABC cycle counting")
    c.leaf(
        group,
        "abc",
        "ABC classes from movement value",
        lambda db, a: (cycle_counting.abc_classes(db, a.as_of), 0),
        "--as-of",
    )
    c.leaf(
        group,
        "plan",
        "plan a count of an ABC class at a plant",
        lambda db, a: (
            cycle_counting.plan_count(
                db,
                c.actor_from(a),
                a.code,
                a.on,
                plant_code=a.plant,
                abc_class=a.abc_class,
                location=a.location,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--on"),
        "--plant",
        "--abc-class",
        c.defaulted("--location", "plant"),
    )
    c.leaf(
        group,
        "list",
        "list cycle counts",
        lambda db, a: (cycle_counting.list_counts(db, a.status), 0),
        "--status",
    )
    c.show_leaf(group, "cycle count", cycle_counting.get_count)
    c.leaf(
        group,
        "lines",
        "count lines with variances",
        lambda db, a: (cycle_counting.count_lines(db, a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "record",
        "record counted quantities as ITEM=qty",
        lambda db, a: (
            cycle_counting.record_count(
                db, c.actor_from(a), a.code, c.parse_quantities(a.counted, "counted")
            ),
            0,
        ),
        "code",
        c.required("--counted"),
    )
    c.leaf(
        group,
        "submit",
        "submit a completed count for approval",
        lambda db, a: (cycle_counting.submit_count(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "approve",
        "approve variances (second person) and adjust stock",
        lambda db, a: (cycle_counting.approve_count(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "cancel",
        "cancel a cycle count",
        lambda db, a: (cycle_counting.cancel_count(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "variance",
        "variance and accuracy summary",
        lambda db, a: (cycle_counting.variance_report(db, a.code), 0),
        "code",
    )

    value = c.add_group(groups, "valuation", "stock valuation reports")
    c.leaf(
        value,
        "consumables",
        "consumable valuation by method",
        lambda db, a: (valuation.consumable_valuation(db, a.plant, a.method), 0),
        "--plant",
        c.defaulted("--method", "both"),
    )
    c.leaf(
        value,
        "totals",
        "valuation totals, FIFO vs weighted average",
        lambda db, a: (valuation.valuation_totals(db, a.plant), 0),
        "--plant",
    )
    c.leaf(
        value,
        "linen",
        "linen valuation by item and pool",
        lambda db, a: (valuation.linen_valuation(db, a.plant), 0),
        "--plant",
    )
    c.leaf(
        value,
        "layers",
        "open FIFO layers for a consumable",
        lambda db, a: (valuation.layer_detail(db, a.consumable), 0),
        c.required("--consumable"),
    )
