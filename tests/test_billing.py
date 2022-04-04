import pytest

from linenloop.billing import (
    generate_invoice,
    issue_invoice,
    list_invoice_lines,
    mark_overdue,
    record_payment,
)
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.errors import ConflictError
from linenloop.inventory import receive_stock
from linenloop.items import add_item


@pytest.fixture()
def seeded(db: Database) -> Database:
    add_customer(
        db,
        "sam",
        "HTL-01",
        "Harbour Hotel",
        "hotel",
        credit_limit_cents=100000,
        payment_terms_days=14,
    )
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_contract(
        db,
        "sam",
        "C-100",
        "HTL-01",
        "2026-12-01",
        delivery_weekdays="mon",
        minimum_charge_cents=5000,
    )
    set_contract_line(db, "sam", "C-100", "SHT-Q", 120, rental_cents=150)
    set_contract_status(db, "sam", "C-100", "active")
    receive_stock(db, "sam", "SHT-Q", 100)
    plan_delivery(db, "sam", "D-1", "C-100", "2026-12-28")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 40)
    pick_delivery(db, "sam", "D-1")
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1")
    return db


def test_invoice_from_deliveries_with_tax(seeded: Database) -> None:
    invoice = generate_invoice(
        seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31", tax_rate_bps=1000
    )
    # 40 sheets at the 150c contract rate = 6000c, above the 5000c minimum.
    assert invoice["subtotal_cents"] == 6000
    assert invoice["tax_cents"] == 600
    assert invoice["total_cents"] == 6600
    assert list_invoice_lines(seeded, "INV-1")[0]["quantity"] == 40


def test_issue_pay_and_overdue(seeded: Database) -> None:
    generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
    issued = issue_invoice(seeded, "sam", "INV-1", "2027-01-01")
    assert issued["due_on"] == "2027-01-15"
    assert [row["code"] for row in mark_overdue(seeded, "sam", "2027-01-16")] == ["INV-1"]
    partial = record_payment(seeded, "sam", "INV-1", 2000, "bank_transfer", "2027-01-20")
    assert partial["balance_cents"] == 4000
    assert partial["status"] == "overdue"
    settled = record_payment(seeded, "sam", "INV-1", 4000, "card", "2027-01-21")
    assert settled["status"] == "paid"
    assert settled["balance_cents"] == 0


def test_overpayment_and_credit_limit_refused(seeded: Database) -> None:
    generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
    issue_invoice(seeded, "sam", "INV-1", "2027-01-01")
    with pytest.raises(ConflictError):
        record_payment(seeded, "sam", "INV-1", 999999, "cash", "2027-01-02")


def test_minimum_charge_tops_up_light_period(seeded: Database) -> None:
    # January has no deliveries: the 5000c contract minimum still applies.
    invoice = generate_invoice(seeded, "sam", "INV-JAN", "HTL-01", "2027-01-01", "2027-01-31")
    assert invoice["subtotal_cents"] == 5000
    descriptions = [line["description"] for line in list_invoice_lines(seeded, "INV-JAN")]
    assert descriptions == ["Contract minimum charge adjustment"]


def test_manual_lines_only_on_drafts(seeded: Database) -> None:
    from linenloop.billing import add_invoice_line
    from linenloop.errors import StateError

    generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
    updated = add_invoice_line(seeded, "sam", "INV-1", "Delivery fee", 1, 2500, tax_rate_bps=1000)
    assert updated["subtotal_cents"] == 8500
    assert updated["tax_cents"] == 850
    issue_invoice(seeded, "sam", "INV-1", "2027-01-01")
    with pytest.raises(StateError):
        add_invoice_line(seeded, "sam", "INV-1", "Late fee", 1, 100)


def test_issue_refuses_empty_and_credit_breach(db: Database) -> None:
    from conftest import make_customer, make_item
    from linenloop.billing import add_invoice_line
    from linenloop.errors import StateError

    make_customer(db, credit_limit_cents=1000)
    make_item(db)
    empty = generate_invoice(db, "sam", "INV-E", "HTL-01", "2027-01-01", "2027-01-31")
    assert empty["total_cents"] == 0
    with pytest.raises(StateError):
        issue_invoice(db, "sam", "INV-E", "2027-02-01")
    add_invoice_line(db, "sam", "INV-E", "Big charge", 1, 5000)
    with pytest.raises(ConflictError):
        issue_invoice(db, "sam", "INV-E", "2027-02-01")


def test_void_rules(seeded: Database) -> None:
    from linenloop.billing import void_invoice
    from linenloop.errors import StateError

    generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
    issue_invoice(seeded, "sam", "INV-1", "2027-01-01")
    record_payment(seeded, "sam", "INV-1", 1000, "cash", "2027-01-02")
    with pytest.raises(ConflictError):
        void_invoice(seeded, "sam", "INV-1")
    generate_invoice(seeded, "sam", "INV-2", "HTL-01", "2026-12-01", "2026-12-31")
    assert void_invoice(seeded, "sam", "INV-2")["status"] == "void"
    with pytest.raises(StateError):
        void_invoice(seeded, "sam", "INV-2")
    with pytest.raises(StateError):
        record_payment(seeded, "sam", "INV-2", 100, "cash", "2027-01-03")


def test_payment_validation(seeded: Database) -> None:
    from linenloop.errors import ValidationError

    generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
    issue_invoice(seeded, "sam", "INV-1", "2027-01-01")
    with pytest.raises(ValidationError):
        record_payment(seeded, "sam", "INV-1", 0, "cash", "2027-01-02")
    with pytest.raises(ValidationError):
        record_payment(seeded, "sam", "INV-1", 100, "barter", "2027-01-02")
    with pytest.raises(ValidationError):
        record_payment(seeded, "sam", "INV-1", 100, "cash", "02/01/2027")


def test_invoice_period_validation(seeded: Database) -> None:
    from linenloop.errors import ValidationError

    with pytest.raises(ValidationError):
        generate_invoice(seeded, "sam", "INV-X", "HTL-01", "2027-02-01", "2027-01-01")
    with pytest.raises(ValidationError):
        generate_invoice(
            seeded, "sam", "INV-X", "HTL-01", "2027-01-01", "2027-01-31", tax_rate_bps=10001
        )
    with pytest.raises(ConflictError):
        generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
        generate_invoice(seeded, "sam", "INV-1", "HTL-01", "2026-12-01", "2026-12-31")
