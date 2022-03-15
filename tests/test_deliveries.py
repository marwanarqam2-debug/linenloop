import pytest

from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    cancel_delivery,
    complete_delivery,
    dispatch_delivery,
    list_delivery_lines,
    pick_delivery,
    plan_delivery,
)
from linenloop.errors import StateError, ValidationError
from linenloop.inventory import move_stock, receive_stock, stock_summary
from linenloop.items import add_item


@pytest.fixture()
def seeded(db: Database) -> Database:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_contract(db, "sam", "C-100", "HTL-01", "2026-12-01", delivery_weekdays="mon,wed,fri")
    set_contract_line(db, "sam", "C-100", "SHT-Q", 120)
    set_contract_status(db, "sam", "C-100", "active")
    receive_stock(db, "sam", "SHT-Q", 300)
    move_stock(
        db, "sam", "SHT-Q", "plant", "customer", 100, customer_code="HTL-01", reason="initial par"
    )
    return db


def test_full_route_cycle(seeded: Database) -> None:
    # 2026-12-28 is a Monday.
    plan_delivery(seeded, "sam", "D-1", "C-100", "2026-12-28", route_name="North")
    add_delivery_line(seeded, "sam", "D-1", "SHT-Q", "deliver", 40)
    add_delivery_line(seeded, "sam", "D-1", "SHT-Q", "collect", 35)
    pick_delivery(seeded, "sam", "D-1")
    dispatch_delivery(seeded, "sam", "D-1")
    complete_delivery(seeded, "sam", "D-1", delivered={"SHT-Q": 38}, collected={"SHT-Q": 35})
    summary = stock_summary(seeded, "SHT-Q")[0]
    assert summary["customer"] == 100 + 38 - 35
    assert summary["wash"] == 35
    assert summary["plant"] == 300 - 100 - 40 + 2
    assert summary["transit"] == 0
    actuals = {
        (line["kind"]): line["quantity_actual"] for line in list_delivery_lines(seeded, "D-1")
    }
    assert actuals == {"deliver": 38, "collect": 35}


def test_off_day_and_state_rules(seeded: Database) -> None:
    with pytest.raises(ValidationError):  # 2026-12-29 is a Tuesday
        plan_delivery(seeded, "sam", "D-2", "C-100", "2026-12-29")
    plan_delivery(seeded, "sam", "D-2", "C-100", "2026-12-29", allow_off_day=True)
    with pytest.raises(StateError):
        dispatch_delivery(seeded, "sam", "D-2")
    assert cancel_delivery(seeded, "sam", "D-2")["status"] == "cancelled"


def test_cancel_picked_delivery_returns_stock(seeded: Database) -> None:
    from linenloop.deliveries import cancel_delivery
    from linenloop.inventory import stock_summary

    plan_delivery(seeded, "sam", "D-2", "C-100", "2026-12-28")
    add_delivery_line(seeded, "sam", "D-2", "SHT-Q", "deliver", 30)
    pick_delivery(seeded, "sam", "D-2")
    picked = stock_summary(seeded, "SHT-Q")[0]
    assert picked["transit"] == 30
    assert cancel_delivery(seeded, "sam", "D-2")["status"] == "cancelled"
    summary = stock_summary(seeded, "SHT-Q")[0]
    assert summary["transit"] == 0
    assert summary["plant"] == picked["plant"] + 30


def test_delivery_unknown_items_and_lines_refused(seeded: Database) -> None:
    from linenloop.errors import NotFoundError, ValidationError

    plan_delivery(seeded, "sam", "D-3", "C-100", "2026-12-28")
    with pytest.raises(NotFoundError):
        add_delivery_line(seeded, "sam", "D-3", "NOPE", "deliver", 1)
    add_delivery_line(seeded, "sam", "D-3", "SHT-Q", "deliver", 10)
    pick_delivery(seeded, "sam", "D-3")
    dispatch_delivery(seeded, "sam", "D-3")
    with pytest.raises(ValidationError):
        complete_delivery(seeded, "sam", "D-3", delivered={"TWL-B": 1})
    with pytest.raises(ValidationError):
        complete_delivery(seeded, "sam", "D-3", delivered={"SHT-Q": 11})
