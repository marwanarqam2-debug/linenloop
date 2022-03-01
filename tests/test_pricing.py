from datetime import date

import pytest

from linenloop.contracts import add_contract, set_contract_line
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.items import add_item
from linenloop.pricing import PricingResolver, resolve_rental_price
from linenloop.rate_cards import assign_card, create_card, set_card_line, set_card_status


@pytest.fixture()
def seeded(db: Database) -> tuple[int, int]:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    item = add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    contract = add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01")
    create_card(db, "sam", "RC-2027", "2027 rates")
    set_card_line(db, "sam", "RC-2027", "SHT-Q", 1, 170)
    set_card_line(db, "sam", "RC-2027", "SHT-Q", 100, 150)
    set_card_status(db, "sam", "RC-2027", "active")
    assign_card(db, "sam", "C-1", "RC-2027", "2027-02-01", "2027-12-31")
    return int(contract["id"]), int(item["id"])


def test_catalogue_before_card_effective_date(db: Database, seeded: tuple[int, int]) -> None:
    contract_id, item_id = seeded
    quote = resolve_rental_price(db, contract_id, item_id, "2027-01-15", 120)
    assert (quote.cents, quote.source) == (185, "catalogue")


def test_rate_card_tiers_by_quantity(db: Database, seeded: tuple[int, int]) -> None:
    contract_id, item_id = seeded
    resolver = PricingResolver.from_db(db)
    assert resolver.resolve(contract_id, item_id, date(2027, 3, 1), 99).cents == 170
    quote = resolver.resolve(contract_id, item_id, date(2027, 3, 1), 100)
    assert (quote.cents, quote.source, quote.card_code) == (150, "rate_card", "RC-2027")


def test_contract_override_beats_rate_card(db: Database, seeded: tuple[int, int]) -> None:
    contract_id, item_id = seeded
    set_contract_line(db, "sam", "C-1", "SHT-Q", 120, rental_cents=140)
    quote = resolve_rental_price(db, contract_id, item_id, "2027-03-01", 500)
    assert (quote.cents, quote.source) == (140, "contract_override")


def test_card_without_item_line_falls_back_to_catalogue(
    db: Database, seeded: tuple[int, int]
) -> None:
    contract_id, _ = seeded
    towel = add_item(db, "sam", "TWL-B", "Bath towel", "towel", 95, 1200)
    quote = resolve_rental_price(db, contract_id, int(towel["id"]), "2027-03-01", 50)
    assert (quote.cents, quote.source) == (95, "catalogue")


def test_invoice_prices_deliveries_by_card_tier(db: Database, seeded: tuple[int, int]) -> None:
    from linenloop.billing import generate_invoice, list_invoice_lines
    from linenloop.contracts import set_contract_status
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )
    from linenloop.inventory import receive_stock

    set_contract_line(db, "sam", "C-1", "SHT-Q", 200)
    set_contract_status(db, "sam", "C-1", "active")
    receive_stock(db, "sam", "SHT-Q", 300)
    # 2027-02-01 is a Monday; contract default weekdays include Monday.
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 120)
    pick_delivery(db, "sam", "D-1")
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1")
    invoice = generate_invoice(db, "sam", "INV-1", "HTL-01", "2027-02-01", "2027-02-28")
    assert invoice["total_cents"] == 120 * 150
    lines = list_invoice_lines(db, "INV-1")
    assert lines[0]["unit_cents"] == 150
    assert "RC-2027" in lines[0]["description"]
