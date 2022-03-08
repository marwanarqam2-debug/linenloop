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
    move_stock(
        db, "sam", "SHT-Q", "plant", "customer", 90, customer_code="HTL-01", reason="initial par"
    )
    shortages = par_shortages(db)
    assert shortages[0]["shortage"] == 30
    assert customer_balances(db)[0]["outstanding_cents"] == 0
    values = {row["location"]: row["replacement_value_cents"] for row in stock_value(db)}
    assert values["customer"] == 90 * 2400
    assert list_audit(db, entity="contract")


def test_open_charges_and_route_day(db: Database) -> None:
    from linenloop.charges import add_charge, dispute_charge
    from linenloop.deliveries import add_delivery_line, plan_delivery
    from linenloop.reports import open_charges, route_day_summary
    from linenloop.routes import add_stop, create_route
    from linenloop.vehicles import add_vehicle

    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_charge(db, "sam", "CH-1", "HTL-01", "SHT-Q", "loss", 2, "2027-02-01")
    add_charge(db, "sam", "CH-2", "HTL-01", "SHT-Q", "damage", 1, "2027-02-01", unit_cents=600)
    dispute_charge(db, "sam", "CH-2", "querying")
    rows = open_charges(db)
    by_status = {(r["kind"], r["status"]): r["amount_cents"] for r in rows}
    assert by_status[("loss", "pending")] == 4800
    assert by_status[("damage", "disputed")] == 600

    add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01")
    set_contract_line(db, "sam", "C-1", "SHT-Q", 100)
    set_contract_status(db, "sam", "C-1", "active")
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 50)
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "collect", 45)
    add_vehicle(db, "sam", "VAN-1", "Sprinter", 800_000, 2000)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    add_stop(db, "sam", "R-1", "D-1")
    summary = route_day_summary(db, "2027-02-01")
    assert summary[0]["stops"] == 1
    assert summary[0]["deliver_pieces"] == 50
    assert summary[0]["collect_pieces"] == 45
    assert route_day_summary(db, "2027-02-02") == []
