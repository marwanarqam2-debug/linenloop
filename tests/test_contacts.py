import pytest

from conftest import Cli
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


def test_contact_cli_round_trip(cli: Cli) -> None:
    cli.add_customer()
    assert (
        cli(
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
        )
        == 0
    )
    assert cli("contact", "primary", "--customer", "HTL-01", "--role", "operations") == 0
    assert cli("contact", "list", "--customer", "HTL-01") == 0
    assert cli("contact", "deactivate", "1") == 0
    assert cli("contact", "primary", "--customer", "HTL-01", "--role", "operations") == 2


def test_contact_listing_filters_and_closed_customer(db: Database, hotel: None) -> None:
    from linenloop.customers import set_customer_status
    from linenloop.errors import ValidationError

    add_contact(db, "sam", "HTL-01", "Jo", "operations", email="jo@example.com")
    add_contact(db, "sam", "HTL-01", "Pat", "billing", email="pat@example.com")
    assert [c["name"] for c in list_contacts(db, role="billing")] == ["Pat"]
    with pytest.raises(ValidationError):
        list_contacts(db, role="chef")
    set_customer_status(db, "sam", "HTL-01", "closed")
    with pytest.raises(StateError):
        add_contact(db, "sam", "HTL-01", "Late", "general", email="late@example.com")
