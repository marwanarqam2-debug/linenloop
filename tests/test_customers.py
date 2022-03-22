import pytest

from linenloop.customers import add_customer, get_customer, list_customers, set_customer_status
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_add_and_get(db: Database) -> None:
    row = add_customer(
        db,
        "sam",
        "HTL-01",
        "Harbour Hotel",
        "hotel",
        email="ops@harbour.example",
        credit_limit_cents=500000,
    )
    assert row["code"] == "HTL-01"
    assert row["status"] == "active"
    assert get_customer(db, "HTL-01")["name"] == "Harbour Hotel"
    assert [c["code"] for c in list_customers(db)] == ["HTL-01"]


def test_duplicate_code_refused(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    with pytest.raises(ConflictError):
        add_customer(db, "sam", "HTL-01", "Other", "hotel")


def test_bad_inputs_refused(db: Database) -> None:
    with pytest.raises(ValidationError):
        add_customer(db, "sam", "X1", "X", "castle")
    with pytest.raises(ValidationError):
        add_customer(db, "", "X1", "X", "hotel")
    with pytest.raises(NotFoundError):
        get_customer(db, "NOPE")


def test_status_transitions(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    assert set_customer_status(db, "sam", "HTL-01", "suspended")["status"] == "suspended"
    assert set_customer_status(db, "sam", "HTL-01", "active")["status"] == "active"
    assert set_customer_status(db, "sam", "HTL-01", "closed")["status"] == "closed"
    with pytest.raises(StateError):
        set_customer_status(db, "sam", "HTL-01", "active")


def test_customer_close_blocked_by_open_invoice(db: Database) -> None:
    from conftest import make_customer, make_item
    from linenloop.billing import add_invoice_line, generate_invoice
    from linenloop.errors import ConflictError

    make_customer(db)
    make_item(db)
    generate_invoice(db, "sam", "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    add_invoice_line(db, "sam", "INV-1", "Fee", 1, 1000)
    with pytest.raises(ConflictError):
        set_customer_status(db, "sam", "HTL-01", "closed")
