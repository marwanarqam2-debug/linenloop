from pathlib import Path

import pytest

from linenloop.contracts import add_contract
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import add_item
from linenloop.rate_cards import (
    assign_card,
    create_card,
    list_assignments,
    list_card_lines,
    remove_card_line,
    set_card_line,
    set_card_status,
)


@pytest.fixture()
def seeded(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01")


def active_card(db: Database, code: str = "RC-2027") -> None:
    create_card(db, "sam", code, "2027 hotel rates")
    set_card_line(db, "sam", code, "SHT-Q", 1, 170)
    set_card_line(db, "sam", code, "SHT-Q", 100, 150)
    set_card_status(db, "sam", code, "active")


def test_card_lifecycle_and_immutable_active_lines(db: Database, seeded: None) -> None:
    create_card(db, "sam", "RC-1", "Rates")
    with pytest.raises(StateError):
        set_card_status(db, "sam", "RC-1", "active")  # no lines yet
    set_card_line(db, "sam", "RC-1", "SHT-Q", 1, 170)
    set_card_line(db, "sam", "RC-1", "SHT-Q", 1, 165)  # tier repriced while draft
    assert list_card_lines(db, "RC-1")[0]["rental_cents"] == 165
    set_card_status(db, "sam", "RC-1", "active")
    with pytest.raises(StateError):
        set_card_line(db, "sam", "RC-1", "SHT-Q", 50, 160)
    with pytest.raises(StateError):
        remove_card_line(db, "sam", "RC-1", "SHT-Q", 1)


def test_remove_card_line(db: Database, seeded: None) -> None:
    create_card(db, "sam", "RC-1", "Rates")
    set_card_line(db, "sam", "RC-1", "SHT-Q", 100, 150)
    remove_card_line(db, "sam", "RC-1", "SHT-Q", 100)
    assert list_card_lines(db, "RC-1") == []
    with pytest.raises(NotFoundError):
        remove_card_line(db, "sam", "RC-1", "SHT-Q", 100)


def test_assignment_overlap_refused(db: Database, seeded: None) -> None:
    active_card(db, "RC-A")
    active_card(db, "RC-B")
    assign_card(db, "sam", "C-1", "RC-A", "2027-01-01", "2027-06-30")
    with pytest.raises(ConflictError):
        assign_card(db, "sam", "C-1", "RC-B", "2027-06-30")  # inclusive boundary
    assign_card(db, "sam", "C-1", "RC-B", "2027-07-01")
    rows = list_assignments(db, "C-1")
    assert [r["card_code"] for r in rows] == ["RC-A", "RC-B"]
    assert rows[1]["effective_to"] is None


def test_assignment_requires_active_card_and_sane_dates(db: Database, seeded: None) -> None:
    create_card(db, "sam", "RC-DRAFT", "Draft")
    with pytest.raises(StateError):
        assign_card(db, "sam", "C-1", "RC-DRAFT", "2027-01-01")
    active_card(db)
    with pytest.raises(ValidationError):
        assign_card(db, "sam", "C-1", "RC-2027", "2027-06-01", "2027-01-01")


def test_rate_card_cli_round_trip(tmp_path: Path) -> None:

    from linenloop.cli import main

    path = Path(tmp_path) / "plant.db"
    base = ["--db", str(path), "--actor", "sam"]
    assert (
        main([*base, "customer", "add", "--code", "HTL-01", "--name", "Harbour", "--kind", "hotel"])
        == 0
    )
    assert (
        main(
            [
                *base,
                "item",
                "add",
                "--code",
                "SHT-Q",
                "--name",
                "Sheet",
                "--category",
                "sheet",
                "--rental",
                "1.85",
                "--replacement",
                "24.00",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *base,
                "contract",
                "add",
                "--code",
                "C-1",
                "--customer",
                "HTL-01",
                "--starts",
                "2027-01-01",
            ]
        )
        == 0
    )
    assert main([*base, "rate-card", "create", "--code", "RC-1", "--name", "Rates"]) == 0
    assert (
        main(
            [
                *base,
                "rate-card",
                "line",
                "RC-1",
                "--item",
                "SHT-Q",
                "--min-quantity",
                "100",
                "--rental",
                "1.50",
            ]
        )
        == 0
    )
    assert main([*base, "rate-card", "activate", "RC-1"]) == 0
    assert (
        main(
            [
                *base,
                "rate-card",
                "assign",
                "RC-1",
                "--contract",
                "C-1",
                "--effective-from",
                "2027-02-01",
            ]
        )
        == 0
    )
    assert main([*base, "rate-card", "assignments", "--contract", "C-1"]) == 0
    assert main([*base, "rate-card", "lines", "RC-1"]) == 0
