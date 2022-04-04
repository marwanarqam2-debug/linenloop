import pytest

from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from linenloop.items import add_item, get_item, list_items, retire_item, set_item_price


def test_add_list_price_retire(db: Database) -> None:
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    add_item(db, "sam", "TWL-B", "Bath towel", "towel", 95, 900)
    assert [i["code"] for i in list_items(db, category="sheet")] == ["SHT-Q"]
    assert set_item_price(db, "sam", "SHT-Q", rental_cents=195)["rental_cents"] == 195
    assert retire_item(db, "sam", "TWL-B")["status"] == "retired"
    assert get_item(db, "SHT-Q")["wash_program"] == "standard"


def test_item_validation(db: Database) -> None:
    with pytest.raises(ValidationError):
        add_item(db, "sam", "X1", "X", "curtain", 100, 100)
    with pytest.raises(ValidationError):
        add_item(db, "sam", "X1", "X", "sheet", -1, 100)
    add_item(db, "sam", "X1", "X", "sheet", 100, 100)
    with pytest.raises(ConflictError):
        add_item(db, "sam", "X1", "Y", "sheet", 100, 100)


def test_retire_blocked_by_active_contract(db: Database) -> None:
    from conftest import make_contract, make_customer, make_item
    from linenloop.errors import StateError

    make_customer(db)
    make_item(db)
    make_contract(db)
    with pytest.raises(ConflictError):
        retire_item(db, "sam", "SHT-Q")
    with pytest.raises(StateError):
        set_item_price(db, "sam", "SHT-Q")
    priced = set_item_price(db, "sam", "SHT-Q", rental_cents=200)
    assert priced["rental_cents"] == 200
    assert priced["replacement_cents"] == 2400
    assert [i["code"] for i in list_items(db, category="sheet")] == ["SHT-Q"]
    assert list_items(db, category="towel") == []
