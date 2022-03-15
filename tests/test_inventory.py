import pytest

from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import ConflictError
from linenloop.inventory import (
    adjust_stock,
    customer_stock,
    list_movements,
    move_stock,
    receive_stock,
    stock_summary,
)
from linenloop.items import add_item


@pytest.fixture()
def seeded(db: Database) -> Database:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    receive_stock(db, "sam", "SHT-Q", 200)
    return db


def test_pools_and_movements(seeded: Database) -> None:
    move_stock(
        seeded,
        "sam",
        "SHT-Q",
        "plant",
        "customer",
        120,
        customer_code="HTL-01",
        reason="initial par",
    )
    summary = stock_summary(seeded, "SHT-Q")[0]
    assert (summary["total"], summary["plant"], summary["customer"]) == (200, 80, 120)
    assert customer_stock(seeded, "HTL-01")[0]["quantity"] == 120
    assert len(list_movements(seeded, "SHT-Q")) == 2


def test_overdraw_refused_and_rolled_back(seeded: Database) -> None:
    with pytest.raises(ConflictError):
        move_stock(seeded, "sam", "SHT-Q", "plant", "wash", 201)
    assert stock_summary(seeded, "SHT-Q")[0]["plant"] == 200


def test_adjustment_records_loss(seeded: Database) -> None:
    adjust_stock(seeded, "sam", "SHT-Q", "plant", -3, reason="stocktake shortage")
    assert stock_summary(seeded, "SHT-Q")[0]["total"] == 197
    assert list_movements(seeded)[0]["reason"] == "stocktake shortage"


def test_stock_move_validation(seeded: Database) -> None:
    from linenloop.errors import ConflictError, ValidationError
    from linenloop.inventory import adjust_stock, list_movements, move_stock

    with pytest.raises(ValidationError):
        move_stock(seeded, "sam", "SHT-Q", "plant", "plant", 1)
    with pytest.raises(ValidationError):
        move_stock(seeded, "sam", "SHT-Q", "plant", "customer", 1)  # no customer
    with pytest.raises(ConflictError):
        move_stock(seeded, "sam", "SHT-Q", "retired", "plant", 1)
    with pytest.raises(ValidationError):
        adjust_stock(seeded, "sam", "SHT-Q", "plant", 0)
    move_stock(seeded, "sam", "SHT-Q", "plant", "wash", 5)
    movements = list_movements(seeded, "SHT-Q", limit=2)
    assert len(movements) == 2
    assert movements[0]["id"] > movements[1]["id"]
