import pytest

from linenloop.contracts import (
    add_contract,
    list_contract_lines,
    set_contract_line,
    set_contract_status,
)
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.items import add_item


@pytest.fixture()
def seeded(db: Database) -> Database:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    return db


def test_contract_lifecycle(seeded: Database) -> None:
    add_contract(seeded, "sam", "C-100", "HTL-01", "2027-01-01",
                 delivery_weekdays="mon,thu")
    with pytest.raises(StateError):  # no lines yet
        set_contract_status(seeded, "sam", "C-100", "active")
    set_contract_line(seeded, "sam", "C-100", "SHT-Q", 120)
    assert set_contract_status(seeded, "sam", "C-100", "active")["status"] == "active"
    lines = list_contract_lines(seeded, "C-100")
    assert lines[0]["par_level"] == 120
    assert lines[0]["rental_cents"] == 185


def test_line_override_and_removal(seeded: Database) -> None:
    add_contract(seeded, "sam", "C-100", "HTL-01", "2027-01-01")
    set_contract_line(seeded, "sam", "C-100", "SHT-Q", 10, rental_cents=150)
    assert list_contract_lines(seeded, "C-100")[0]["rental_cents"] == 150
    set_contract_line(seeded, "sam", "C-100", "SHT-Q", 0)
    assert list_contract_lines(seeded, "C-100") == []


def test_contract_validation(seeded: Database) -> None:
    with pytest.raises(ValidationError):
        add_contract(seeded, "sam", "C-1", "HTL-01", "2027-02-01", ends_on="2027-01-01")
    with pytest.raises(ValidationError):
        add_contract(seeded, "sam", "C-1", "HTL-01", "2027-01-01",
                     delivery_weekdays="funday")
