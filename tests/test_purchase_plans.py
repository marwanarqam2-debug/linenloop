"""Purchasing plans: generation maths, approval, conversion to orders."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from conftest import ACTOR, make_consumable, make_plant, make_supplier_offer
from linenloop import consumables, purchase_orders, purchase_plan_lines, purchase_plans, suppliers
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError

TODAY = date.today().isoformat()


def seed_detergent(db: Database, *, with_supplier: bool = True) -> None:
    """DET-ALK: 500 on hand after issuing 1000 today; pack 500 at 400c, lead 4."""
    make_plant(db)
    make_consumable(db, "DET-ALK", "Alkali", "chemical", unit="ml")
    consumables.receive_consumable(
        db, ACTOR, "DET-ALK", 1500, total_cost_cents=1200, plant_code="NORTH"
    )
    consumables.issue_consumable(db, ACTOR, "DET-ALK", 1000, plant_code="NORTH")
    if with_supplier:
        make_supplier_offer(
            db,
            "CHEMCO",
            "Chem Co",
            "ALK-500",
            "Alkali 500ml",
            400,
            "DET-ALK",
            lead_time_days=4,
            pack_quantity=500,
        )


def generate(db: Database, code: str = "PLAN-1") -> dict[str, object]:
    return purchase_plans.generate_plan(
        db,
        ACTOR,
        code,
        TODAY,
        plant_code="NORTH",
        horizon_days=6,
        window_days=10,
        service_level_percent=95,
    )


def test_generate_plan_exact_line(db: Database) -> None:
    seed_detergent(db)
    plan = generate(db)
    assert plan["status"] == "draft"
    assert plan["lines"] == 1
    assert plan["estimated_cost_cents"] == 1200
    (line,) = purchase_plans.plan_lines(db, "PLAN-1")
    # Mean 100/day, stddev 300 over the 10-day window (one 1000 issue).
    assert line["daily_mean_milli"] == 100000
    assert line["daily_stddev_milli"] == 300000
    assert line["on_hand"] == 500
    assert line["safety_stock"] == 987
    assert line["reorder_point"] == 1387
    assert line["need_quantity"] == 1487
    assert line["packs"] == 3
    assert line["supplier_code"] == "CHEMCO"
    assert line["need_by_on"] == TODAY  # already below safety stock
    assert line["order_by_on"] == (date.today() - timedelta(days=4)).isoformat()
    assert "expedite" in str(line["reason"])


def test_generate_skips_covered_stock(db: Database) -> None:
    seed_detergent(db)
    consumables.receive_consumable(db, ACTOR, "DET-ALK", 100000, plant_code="NORTH")
    plan = generate(db)
    assert plan["lines"] == 0
    with pytest.raises(ConflictError):
        purchase_plan_lines.approve_plan(db, "pat", "PLAN-1")


def test_generate_names_unsourced_consumable(db: Database) -> None:
    seed_detergent(db, with_supplier=False)
    generate(db)
    (line,) = purchase_plans.plan_lines(db, "PLAN-1")
    assert line["supplier_code"] is None
    assert line["packs"] == 0
    assert "no active supplier" in str(line["reason"])


def test_generate_reorder_level_without_history(db: Database) -> None:
    make_plant(db)
    consumables.add_consumable(
        db, ACTOR, "PKG-BAG", "Bags", "packaging", unit="piece", reorder_level=100
    )
    suppliers.add_supplier(db, ACTOR, "PACKCO", "Pack Co", lead_time_days=2)
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "PACKCO",
        "BAG-50",
        "Bag pack",
        900,
        consumable_code="PKG-BAG",
        pack_quantity=50,
    )
    generate(db)
    (line,) = purchase_plans.plan_lines(db, "PLAN-1")
    assert line["need_quantity"] == 100
    assert line["packs"] == 2
    assert "reorder level" in str(line["reason"])


def test_generate_duplicate_code_and_bad_service_level(db: Database) -> None:
    seed_detergent(db)
    generate(db)
    with pytest.raises(ConflictError):
        generate(db)
    with pytest.raises(ValidationError):
        purchase_plans.generate_plan(db, ACTOR, "PLAN-2", TODAY, service_level_percent=100)


def test_on_order_reduces_need(db: Database) -> None:
    seed_detergent(db)
    purchase_orders.create_purchase_order(db, ACTOR, "PO-9", "CHEMCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, "PO-9", "ALK-500", 2)
    purchase_orders.approve_purchase_order(db, "pat", "PO-9")
    generate(db)
    (line,) = purchase_plans.plan_lines(db, "PLAN-1")
    assert line["on_order"] == 1000
    assert line["need_quantity"] == 487
    assert line["packs"] == 1


def test_adjust_and_add_line(db: Database) -> None:
    seed_detergent(db)
    consumables.add_consumable(db, ACTOR, "DET-ACID", "Acid", "chemical", unit="ml")
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "CHEMCO",
        "ACID-500",
        "Acid 500ml",
        600,
        consumable_code="DET-ACID",
        pack_quantity=500,
        min_order_quantity=2,
    )
    generate(db)
    adjusted = purchase_plan_lines.adjust_plan_line(db, ACTOR, "PLAN-1", "DET-ALK", 5)
    assert adjusted["packs"] == 5
    assert adjusted["estimated_cost_cents"] == 2000
    skipped = purchase_plan_lines.adjust_plan_line(db, ACTOR, "PLAN-1", "DET-ALK", 0)
    assert skipped["status"] == "skipped"
    with pytest.raises(ConflictError):
        purchase_plan_lines.add_plan_line(db, ACTOR, "PLAN-1", "DET-ACID", 1)
    added = purchase_plan_lines.add_plan_line(db, ACTOR, "PLAN-1", "DET-ACID", 2)
    assert added["estimated_cost_cents"] == 1200
    with pytest.raises(ConflictError):
        purchase_plan_lines.add_plan_line(db, ACTOR, "PLAN-1", "DET-ACID", 2)


def test_approve_needs_second_person(db: Database) -> None:
    seed_detergent(db)
    generate(db)
    with pytest.raises(ConflictError):
        purchase_plan_lines.approve_plan(db, ACTOR, "PLAN-1")
    plan = purchase_plan_lines.approve_plan(db, "pat", "PLAN-1")
    assert plan["status"] == "approved"
    assert plan["approved_by"] == "pat"
    with pytest.raises(StateError):
        purchase_plan_lines.adjust_plan_line(db, ACTOR, "PLAN-1", "DET-ALK", 1)


def test_convert_drafts_purchase_orders(db: Database) -> None:
    seed_detergent(db)
    generate(db)
    purchase_plan_lines.approve_plan(db, "pat", "PLAN-1")
    result = purchase_plans.convert_plan(db, ACTOR, "PLAN-1", "PO-PLAN", ordered_on=TODAY)
    assert result["status"] == "converted"
    assert result["skipped_lines"] == 0
    (drafted,) = result["drafted_orders"]  # type: ignore[attr-defined]
    assert drafted["purchase_order_code"] == "PO-PLAN-1"
    order = purchase_orders.get_purchase_order(db, "PO-PLAN-1")
    assert order["status"] == "draft"
    assert order["total_cents"] == 1200
    (line,) = purchase_plans.plan_lines(db, "PLAN-1")
    assert line["status"] == "converted"
    assert line["purchase_order_code"] == "PO-PLAN-1"
    with pytest.raises(StateError):
        purchase_plans.convert_plan(db, ACTOR, "PLAN-1", "PO-AGAIN")


def test_convert_skips_unsourced_lines(db: Database) -> None:
    seed_detergent(db)
    consumables.add_consumable(
        db, ACTOR, "PKG-BAG", "Bags", "packaging", unit="piece", reorder_level=10
    )
    generate(db)
    purchase_plan_lines.approve_plan(db, "pat", "PLAN-1")
    result = purchase_plans.convert_plan(db, ACTOR, "PLAN-1", "PO-PLAN")
    assert result["status"] == "approved"  # partial: one line unsourced
    assert result["skipped_lines"] == 1
    with pytest.raises(ConflictError):
        purchase_plans.cancel_plan(db, ACTOR, "PLAN-1")


def test_cancel_and_overdue(db: Database) -> None:
    seed_detergent(db)
    generate(db)
    purchase_plan_lines.approve_plan(db, "pat", "PLAN-1")
    overdue = purchase_plans.overdue_plan_lines(db, TODAY)
    assert len(overdue) == 1
    assert overdue[0]["days_overdue"] == 4
    assert overdue[0]["plan_code"] == "PLAN-1"
    cancelled = purchase_plans.cancel_plan(db, ACTOR, "PLAN-1", "superseded")
    assert cancelled["status"] == "cancelled"
    assert purchase_plans.list_plans(db, "cancelled")[0]["code"] == "PLAN-1"
    with pytest.raises(NotFoundError):
        purchase_plans.get_plan(db, "PLAN-X")
