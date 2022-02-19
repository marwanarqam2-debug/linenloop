import pytest

from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.sites import add_site, get_site, list_sites, require_active_site, set_site_status


@pytest.fixture()
def hotel(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_customer(db, "sam", "HTL-02", "Airport Hotel", "hotel")


def test_add_and_get_site(db: Database, hotel: None) -> None:
    site = add_site(
        db,
        "sam",
        "HTL-01",
        "north",
        "North Wing",
        address="1 Harbour Road",
        access_notes="Loading dock B",
        window_start="06:00",
        window_end="09:30",
        latitude=51.5,
        longitude=-0.12,
    )
    assert site["customer_code"] == "HTL-01"
    assert site["status"] == "active"
    assert site["window_start"] == "06:00"
    assert get_site(db, "HTL-01", "north")["latitude"] == 51.5


def test_site_codes_are_unique_per_customer_not_globally(db: Database, hotel: None) -> None:
    add_site(db, "sam", "HTL-01", "north", "North Wing")
    add_site(db, "sam", "HTL-02", "north", "North Terminal")
    with pytest.raises(ConflictError):
        add_site(db, "sam", "HTL-01", "north", "Duplicate")


def test_site_for_unknown_customer_fails(db: Database) -> None:
    with pytest.raises(NotFoundError):
        add_site(db, "sam", "NOPE", "north", "North")


def test_delivery_window_validation(db: Database, hotel: None) -> None:
    with pytest.raises(ValidationError):
        add_site(db, "sam", "HTL-01", "a", "A", window_start="06:00")
    with pytest.raises(ValidationError):
        add_site(db, "sam", "HTL-01", "a", "A", window_start="09:00", window_end="06:00")
    with pytest.raises(ValidationError):
        add_site(db, "sam", "HTL-01", "a", "A", window_start="25:00", window_end="26:00")


def test_coordinate_validation(db: Database, hotel: None) -> None:
    with pytest.raises(ValidationError):
        add_site(db, "sam", "HTL-01", "a", "A", latitude=51.5)
    with pytest.raises(ValidationError):
        add_site(db, "sam", "HTL-01", "a", "A", latitude=91.0, longitude=0.0)
    with pytest.raises(ValidationError):
        add_site(db, "sam", "HTL-01", "a", "A", latitude=float("nan"), longitude=0.0)


def test_list_sites_filters(db: Database, hotel: None) -> None:
    add_site(db, "sam", "HTL-01", "north", "North")
    add_site(db, "sam", "HTL-01", "south", "South")
    add_site(db, "sam", "HTL-02", "north", "North")
    set_site_status(db, "sam", "HTL-01", "south", "closed")
    assert [s["code"] for s in list_sites(db, "HTL-01")] == ["north", "south"]
    assert [s["code"] for s in list_sites(db, status="closed")] == ["south"]
    assert len(list_sites(db)) == 3


def test_site_close_and_reopen(db: Database, hotel: None) -> None:
    add_site(db, "sam", "HTL-01", "north", "North")
    assert set_site_status(db, "sam", "HTL-01", "north", "closed")["status"] == "closed"
    with pytest.raises(StateError):
        require_active_site(db, "HTL-01", "north")
    assert set_site_status(db, "sam", "HTL-01", "north", "active")["status"] == "active"
    with pytest.raises(StateError):
        set_site_status(db, "sam", "HTL-01", "north", "active")


def test_contract_links_to_site_and_blocks_site_closure(db: Database, hotel: None) -> None:
    from linenloop.contracts import (
        add_contract,
        get_contract,
        set_contract_line,
        set_contract_status,
    )
    from linenloop.items import add_item

    add_site(db, "sam", "HTL-01", "north", "North Wing")
    contract = add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01", site_code="north")
    assert contract["site_code"] == "north"
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    set_contract_line(db, "sam", "C-1", "SHT-Q", 100)
    set_contract_status(db, "sam", "C-1", "active")
    with pytest.raises(ConflictError):
        set_site_status(db, "sam", "HTL-01", "north", "closed")
    assert get_contract(db, "C-1")["site_name"] == "North Wing"


def test_contract_rejects_site_of_another_customer(db: Database, hotel: None) -> None:
    from linenloop.contracts import add_contract

    add_site(db, "sam", "HTL-02", "north", "North Terminal")
    with pytest.raises(NotFoundError):
        add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01", site_code="north")


def test_site_cli_round_trip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from pathlib import Path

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
                "site",
                "add",
                "--customer",
                "HTL-01",
                "--code",
                "north",
                "--name",
                "North Wing",
                "--window-start",
                "06:00",
                "--window-end",
                "09:00",
                "--latitude",
                "51.5",
                "--longitude",
                "-0.12",
            ]
        )
        == 0
    )
    assert main([*base, "site", "show", "--customer", "HTL-01", "north"]) == 0
    assert main([*base, "site", "list", "--customer", "HTL-01"]) == 0
    assert main([*base, "site", "close", "--customer", "HTL-01", "north"]) == 0
    assert main([*base, "site", "activate", "--customer", "HTL-01", "north"]) == 0
