from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.inventory import move_stock, receive_stock
from linenloop.items import add_item
from linenloop.reports import customer_balances, list_audit, par_shortages, stock_value


def test_par_shortages_and_balances(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_contract(db, "sam", "C-100", "HTL-01", "2026-12-01")
    set_contract_line(db, "sam", "C-100", "SHT-Q", 120)
    set_contract_status(db, "sam", "C-100", "active")
    receive_stock(db, "sam", "SHT-Q", 200)
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 90,
               customer_code="HTL-01", reason="initial par")
    shortages = par_shortages(db)
    assert shortages[0]["shortage"] == 30
    assert customer_balances(db)[0]["outstanding_cents"] == 0
    values = {row["location"]: row["replacement_value_cents"] for row in stock_value(db)}
    assert values["customer"] == 90 * 2400
    assert list_audit(db, entity="contract")
