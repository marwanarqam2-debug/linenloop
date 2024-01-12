"""Banqueting packages, event orders, scheduling and billing."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from hospitality_seed import OTHER, confirmed_event, seed_event, seed_hotel, seed_package
from linenloop import (
    event_billing,
    event_lifecycle,
    event_orders,
    event_packages,
    event_schedule,
    event_settlement,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_package_recipe_and_quantity(db: Database) -> None:
    seed_hotel(db)
    seed_package(db)
    package = event_packages.get_package(db, "PKG-WED")
    assert package["base_price_cents"] == 500
    assert [line["item_code"] for line in package["lines"]] == ["NAP", "TBL"]
    # 100 guests x 1 napkin + 10% spare = 110; 100 x 0.125 cloths = 13.
    assert event_packages.package_quantity(100, 1000, 1000) == 110
    assert event_packages.package_quantity(100, 125, 0) == 13
    assert event_packages.package_quantity(101, 1000, 0) == 101
    with pytest.raises(ValidationError):
        event_packages.create_package(db, ACTOR, "PKG-X", "Bad", "wedding", 100, 100, 50, 0, 0, 0)
    with pytest.raises(ValidationError):
        event_packages.set_package_line(db, ACTOR, "PKG-WED", "NAP", 1000, -1, 0)
    with pytest.raises(ValidationError):
        event_packages.set_package_line(db, ACTOR, "PKG-WED", "NAP", 1000, 40.5, 0)  # type: ignore[arg-type]


def test_event_from_package_snapshots_and_estimate(db: Database) -> None:
    seed_hotel(db)
    seed_event(db)
    event = event_orders.get_event(db, "EV-1")
    lines = {line["item_code"]: line for line in event["lines"]}
    assert lines["NAP"]["quantity"] == 110
    assert lines["NAP"]["source"] == "package"
    assert lines["TBL"]["quantity"] == 13
    # Base 100x500 + setup 10000 + teardown 8000 + napkins 110x40
    # + cloths 13x450 = 50000+18000+4400+5850.
    assert event["estimate_cents"] == 78250
    # Repricing the package does not move the snapshot.
    event_packages.set_package_line(db, ACTOR, "PKG-WED", "NAP", 1000, 99, 1000)
    assert event_orders.get_event(db, "EV-1")["estimate_cents"] == 78250


def test_event_guest_bounds_and_window(db: Database) -> None:
    seed_hotel(db)
    seed_package(db)
    with pytest.raises(ValidationError) as exc:
        event_orders.create_event(
            db,
            ACTOR,
            "EV-S",
            "HTL-01",
            "north",
            "NORTH",
            "Small",
            "wedding",
            "Ballroom",
            "2027-04-10T18:00",
            "2027-04-10T23:00",
            "2027-04-10T14:00",
            "2027-04-11T01:00",
            40,
            package_code="PKG-WED",
        )
    assert "at least 50 guests" in exc.value.message
    with pytest.raises(ValidationError):
        event_orders.create_event(
            db,
            ACTOR,
            "EV-S",
            "HTL-01",
            "north",
            "NORTH",
            "Backwards",
            "wedding",
            "Ballroom",
            "2027-04-10T18:00",
            "2027-04-10T23:00",
            "2027-04-10T19:00",
            "2027-04-11T01:00",
            100,
            package_code="PKG-WED",
        )
    with pytest.raises(ValidationError):
        event_orders.create_event(
            db,
            ACTOR,
            "EV-S",
            "HTL-01",
            "north",
            "NORTH",
            "Seconds",
            "wedding",
            "Ballroom",
            "2027-04-10T18:00:30",
            "2027-04-10T23:00",
            "2027-04-10T14:00",
            "2027-04-11T01:00",
            100,
            package_code="PKG-WED",
        )


def test_update_guests_rederives_package_lines(db: Database) -> None:
    seed_hotel(db)
    seed_event(db)
    event = event_orders.update_guests(db, ACTOR, "EV-1", 200)
    lines = {line["item_code"]: line for line in event["lines"]}
    assert lines["NAP"]["quantity"] == 220
    assert lines["TBL"]["quantity"] == 25
    assert event["guests"] == 200
    with pytest.raises(ValidationError):
        event_orders.update_guests(db, ACTOR, "EV-1", 400)


def test_confirm_creates_tasks_and_holds_venue(db: Database) -> None:
    seed_hotel(db)
    confirmed_event(db)
    tasks = event_schedule.list_tasks(db, event_code="EV-1")
    assert [task["kind"] for task in tasks] == [
        "delivery",
        "setup",
        "collection",
        "teardown",
    ] or sorted(task["kind"] for task in tasks) == ["collection", "delivery", "setup", "teardown"]
    assert all(task["crew_size"] == 3 for task in tasks)
    assert event_schedule.crew_demand(db, "2027-04-10")["total_crew"] == 6
    # A second event in the same venue window cannot confirm.
    event_orders.create_event(
        db,
        ACTOR,
        "EV-2",
        "HTL-01",
        "north",
        "NORTH",
        "Clash",
        "gala",
        "Ballroom",
        "2027-04-10T19:00",
        "2027-04-10T22:00",
        "2027-04-10T16:00",
        "2027-04-10T23:30",
        100,
        package_code="PKG-WED",
    )
    with pytest.raises(ConflictError) as exc:
        event_lifecycle.confirm_event(db, ACTOR, "EV-2")
    assert "held by EV-1" in exc.value.message
    # A different venue confirms fine.
    event_orders.create_event(
        db,
        ACTOR,
        "EV-3",
        "HTL-01",
        "north",
        "NORTH",
        "Elsewhere",
        "gala",
        "Terrace",
        "2027-04-10T19:00",
        "2027-04-10T22:00",
        "2027-04-10T16:00",
        "2027-04-10T23:30",
        100,
        package_code="PKG-WED",
    )
    event_lifecycle.confirm_event(db, ACTOR, "EV-3")
    assert event_orders.get_event(db, "EV-3")["status"] == "confirmed"


def test_confirm_without_lines_refused(db: Database) -> None:
    seed_hotel(db)
    event_orders.create_event(
        db,
        ACTOR,
        "EV-0",
        "HTL-01",
        "north",
        "NORTH",
        "Bare",
        "meeting",
        "Room 1",
        "2027-04-10T09:00",
        "2027-04-10T10:00",
        "2027-04-10T08:00",
        "2027-04-10T11:00",
        10,
    )
    with pytest.raises(StateError):
        event_lifecycle.confirm_event(db, ACTOR, "EV-0")
    event_orders.set_event_line(db, ACTOR, "EV-0", "NAP", 20, 40)
    event_lifecycle.confirm_event(db, ACTOR, "EV-0")
    with pytest.raises(StateError):
        event_orders.set_event_line(db, ACTOR, "EV-0", "NAP", 30, 40)


def test_cancellation_fee_tiers(db: Database) -> None:
    assert event_lifecycle.cancellation_fee_bps(30) == 0
    assert event_lifecycle.cancellation_fee_bps(29) == 2500
    assert event_lifecycle.cancellation_fee_bps(14) == 2500
    assert event_lifecycle.cancellation_fee_bps(13) == 5000
    assert event_lifecycle.cancellation_fee_bps(7) == 5000
    assert event_lifecycle.cancellation_fee_bps(6) == 10000
    assert event_lifecycle.cancellation_fee_bps(-1) == 10000
    seed_hotel(db)
    confirmed_event(db)
    cancelled = event_lifecycle.cancel_event(db, ACTOR, "EV-1", "2027-03-27", "venue refurbishment")
    # 14 days before: 25% of the 78250 estimate, half-up.
    assert cancelled["cancellation_fee_cents"] == 19563
    assert cancelled["status"] == "cancelled"
    tasks = event_schedule.list_tasks(db, event_code="EV-1")
    assert all(task["status"] == "cancelled" for task in tasks)
    with pytest.raises(StateError):
        event_lifecycle.cancel_event(db, ACTOR, "EV-1", "2027-03-28", "again")


def test_draft_cancellation_is_free(db: Database) -> None:
    seed_hotel(db)
    seed_event(db)
    cancelled = event_lifecycle.cancel_event(db, ACTOR, "EV-1", "2027-04-09", "changed mind")
    assert cancelled["cancellation_fee_cents"] == 0


def _run_event_to_teardown(db: Database) -> None:
    confirmed_event(db)
    event_settlement.advance_event(db, ACTOR, "EV-1", "setup")
    event_settlement.record_delivery(db, ACTOR, "EV-1", "NAP", 110)
    event_settlement.record_delivery(db, ACTOR, "EV-1", "TBL", 13)
    event_settlement.advance_event(db, ACTOR, "EV-1", "in_service")
    event_settlement.record_return(db, ACTOR, "EV-1", "NAP", 100, 4, 2)
    event_settlement.record_return(db, ACTOR, "EV-1", "TBL", 12, 0, 1)
    event_settlement.advance_event(db, ACTOR, "EV-1", "teardown")


def test_delivery_return_bounds(db: Database) -> None:
    seed_hotel(db)
    confirmed_event(db)
    with pytest.raises(ValidationError):
        event_settlement.record_delivery(db, ACTOR, "EV-1", "NAP", 111)
    with pytest.raises(ValidationError):
        event_settlement.record_delivery(db, ACTOR, "EV-1", "SHT-Q", 1)
    event_settlement.record_delivery(db, ACTOR, "EV-1", "NAP", 110)
    event_settlement.advance_event(db, ACTOR, "EV-1", "setup")
    with pytest.raises(StateError) as exc:
        event_settlement.advance_event(db, ACTOR, "EV-1", "in_service")
    assert "undelivered" in exc.value.message
    event_settlement.record_delivery(db, ACTOR, "EV-1", "TBL", 13)
    event_settlement.advance_event(db, ACTOR, "EV-1", "in_service")
    with pytest.raises(ValidationError):
        event_settlement.record_return(db, ACTOR, "EV-1", "NAP", 111, 0, 0)
    with pytest.raises(ValidationError):
        event_settlement.record_return(db, ACTOR, "EV-1", "NAP", 0, 0, 0)
    with pytest.raises(StateError):
        event_settlement.advance_event(db, ACTOR, "EV-1", "completed")


def test_completion_settlement_and_outstanding(db: Database) -> None:
    seed_hotel(db)
    _run_event_to_teardown(db)
    outstanding = event_settlement.outstanding_returns(db)
    assert [(row["item_code"], row["outstanding"]) for row in outstanding] == [("NAP", 4)]
    with pytest.raises(StateError) as exc:
        event_settlement.advance_event(db, ACTOR, "EV-1", "completed")
    assert "pending teardown" in exc.value.message
    for task in event_schedule.list_tasks(db, event_code="EV-1", status="pending"):
        if task["kind"] in ("teardown", "collection"):
            event_schedule.complete_task(db, ACTOR, str(task["code"]))
    with pytest.raises(StateError) as exc:
        event_settlement.advance_event(db, ACTOR, "EV-1", "completed")
    assert "unreturned" in exc.value.message
    completed = event_settlement.advance_event(
        db, ACTOR, "EV-1", "completed", declare_unreturned_lost=True
    )
    lines = {line["item_code"]: line for line in completed["lines"]}
    assert lines["NAP"]["lost_qty"] == 6
    assert event_settlement.outstanding_returns(db) == []


def test_billing_exact_and_payment_rules(db: Database) -> None:
    seed_hotel(db)
    _run_event_to_teardown(db)
    for task in event_schedule.list_tasks(db, event_code="EV-1", status="pending"):
        event_schedule.complete_task(db, ACTOR, str(task["code"]))
    event_settlement.advance_event(db, ACTOR, "EV-1", "completed", declare_unreturned_lost=True)
    bill = event_billing.bill_event(db, ACTOR, "BILL-1", "EV-1", "2027-04-12", 14, 1000)
    # Base 50000 + fees 18000 + rental 110x40+13x450=10250
    # + loss 6x300+1x5000=6800 + damage 4x250=1000 => 86050, tax 10%.
    assert bill["subtotal_cents"] == 86050
    assert bill["tax_cents"] == 8605
    assert bill["total_cents"] == 94655
    assert bill["due_on"] == "2027-04-26"
    kinds = [(line["kind"], line["amount_cents"]) for line in bill["lines"]]
    assert ("loss", 1800) in kinds
    assert ("damage", 1000) in kinds
    with pytest.raises(ConflictError):
        event_billing.bill_event(db, ACTOR, "BILL-2", "EV-1", "2027-04-12", 14, 1000)
    with pytest.raises(ValidationError):
        event_billing.pay_bill(db, ACTOR, "BILL-1", 94654, "2027-04-20", "card")
    with pytest.raises(StateError):
        event_billing.void_bill(db, ACTOR, "BILL-1", "wrong")
    voided = event_billing.void_bill(db, OTHER, "BILL-1", "wrong tax rate")
    assert voided["status"] == "void"
    rebill = event_billing.bill_event(db, ACTOR, "BILL-2", "EV-1", "2027-04-13", 14, 0)
    assert rebill["total_cents"] == 86050
    paid = event_billing.pay_bill(db, ACTOR, "BILL-2", 86050, "2027-04-20", "bank_transfer")
    assert paid["status"] == "paid"
    with pytest.raises(StateError):
        event_billing.pay_bill(db, ACTOR, "BILL-2", 86050, "2027-04-21", "card")


def test_billing_needs_completed_and_revenue(db: Database) -> None:
    seed_hotel(db)
    confirmed_event(db)
    with pytest.raises(StateError):
        event_billing.bill_event(db, ACTOR, "BILL-1", "EV-1", "2027-04-12", 14, 1000)
    revenue = event_billing.event_revenue(db, "2027-04-01", "2027-04-30")
    assert revenue["billed_cents"] == 0
    assert revenue["cancellation_fees_cents"] == 0
    event_lifecycle.cancel_event(db, ACTOR, "EV-1", "2027-04-09", "late cancel")
    revenue = event_billing.event_revenue(db, "2027-04-01", "2027-04-30")
    assert revenue["cancellation_fees_cents"] == 78250
    assert revenue["fee_events"] == 1


def test_task_reschedule_cancel_overdue(db: Database) -> None:
    seed_hotel(db)
    confirmed_event(db)
    tasks = event_schedule.list_tasks(db, event_code="EV-1")
    setup = next(task for task in tasks if task["kind"] == "setup")
    moved = event_schedule.reschedule_task(
        db, ACTOR, str(setup["code"]), "2027-04-10T13:00", "earlier access"
    )
    assert moved["scheduled_at"] == "2027-04-10T13:00"
    with pytest.raises(ValidationError):
        event_schedule.reschedule_task(db, ACTOR, str(setup["code"]), "2027-04-10T13:00", "same")
    overdue = event_schedule.overdue_tasks(db, "2027-04-10T15:00")
    assert {row["kind"] for row in overdue} == {"delivery", "setup"}
    extra = event_schedule.add_task(
        db, ACTOR, "EV-1", "other", "2027-04-10T17:00", 1, "chair covers"
    )
    assert extra["code"].startswith("TSK-")
    cancelled = event_schedule.cancel_task(db, ACTOR, str(extra["code"]), "not needed")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        event_schedule.complete_task(db, ACTOR, str(extra["code"]))
    calendar = event_schedule.event_calendar(db, "2027-04-01", "2027-04-30")
    assert [row["code"] for row in calendar] == ["EV-1"]


def test_retire_package_with_open_event_refused(db: Database) -> None:
    seed_hotel(db)
    seed_event(db)
    with pytest.raises(StateError):
        event_packages.retire_package(db, ACTOR, "PKG-WED")
    event_lifecycle.cancel_event(db, ACTOR, "EV-1", "2027-03-01", "off")
    retired = event_packages.retire_package(db, ACTOR, "PKG-WED")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        event_packages.set_package_line(db, ACTOR, "PKG-WED", "NAP", 1000, 40, 0)
