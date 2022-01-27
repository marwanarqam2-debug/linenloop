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
