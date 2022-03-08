from pathlib import Path

import pytest

from linenloop.contacts import (
    add_contact,
    deactivate_contact,
    list_contacts,
    primary_contact,
    set_primary_contact,
)
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.sites import add_site


@pytest.fixture()
def hotel(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")


def test_add_contact_requires_a_way_to_reach_them(db: Database, hotel: None) -> None:
    with pytest.raises(StateError):
        add_contact(db, "sam", "HTL-01", "Jo", role="operations")
    contact = add_contact(db, "sam", "HTL-01", "Jo", role="operations", phone="555-0100")
    assert contact["customer_code"] == "HTL-01"
    assert contact["is_primary"] == 0


def test_primary_is_unique_per_role(db: Database, hotel: None) -> None:
    first = add_contact(
        db, "sam", "HTL-01", "Jo", "operations", email="jo@example.com", primary=True
    )
    second = add_contact(
        db, "sam", "HTL-01", "Kim", "operations", email="kim@example.com", primary=True
    )
    billing = add_contact(
        db, "sam", "HTL-01", "Pat", "billing", email="pat@example.com", primary=True
    )
    assert primary_contact(db, "HTL-01", "operations")["id"] == second["id"]
    assert primary_contact(db, "HTL-01", "billing")["id"] == billing["id"]
    set_primary_contact(db, "sam", int(first["id"]))
    assert primary_contact(db, "HTL-01", "operations")["name"] == "Jo"


def test_primary_contact_missing_is_not_found(db: Database, hotel: None) -> None:
    with pytest.raises(NotFoundError):
        primary_contact(db, "HTL-01", "housekeeping")


def test_deactivating_primary_leaves_role_uncovered(db: Database, hotel: None) -> None:
    contact = add_contact(
        db, "sam", "HTL-01", "Jo", "operations", email="jo@example.com", primary=True
    )
    deactivate_contact(db, "sam", int(contact["id"]))
    with pytest.raises(NotFoundError):
        primary_contact(db, "HTL-01", "operations")
    assert list_contacts(db, "HTL-01") == []
    assert len(list_contacts(db, "HTL-01", status=None)) == 1
    with pytest.raises(StateError):
        deactivate_contact(db, "sam", int(contact["id"]))


def test_contact_site_link_and_validation(db: Database, hotel: None) -> None:
    add_site(db, "sam", "HTL-01", "north", "North Wing")
    contact = add_contact(
        db, "sam", "HTL-01", "Jo", "housekeeping", email="jo@example.com", site_code="north"
    )
    assert contact["site_code"] == "north"
    with pytest.raises(ValidationError):
        add_contact(db, "sam", "HTL-01", "Jo", "chef", email="jo@example.com")
    with pytest.raises(ValidationError):
        add_contact(db, "sam", "HTL-01", "Jo", "general", email="not-an-email")


def test_contact_cli_round_trip(tmp_path: Path) -> None:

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
                "contact",
                "add",
                "--customer",
                "HTL-01",
                "--name",
                "Jo",
                "--role",
                "operations",
                "--email",
                "jo@example.com",
                "--primary",
            ]
        )
        == 0
    )
    assert main([*base, "contact", "primary", "--customer", "HTL-01", "--role", "operations"]) == 0
    assert main([*base, "contact", "list", "--customer", "HTL-01"]) == 0
    assert main([*base, "contact", "deactivate", "1"]) == 0
    assert main([*base, "contact", "primary", "--customer", "HTL-01", "--role", "operations"]) == 2
