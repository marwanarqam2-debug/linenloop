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


def _delivered_invoice(db: Database) -> None:
    """One delivered route invoiced and issued, for revenue/balance reports."""
    from linenloop.billing import generate_invoice, issue_invoice
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )

    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel", credit_limit_cents=10_000_000)
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01")
    set_contract_line(db, "sam", "C-1", "SHT-Q", 100)
    set_contract_status(db, "sam", "C-1", "active")
    receive_stock(db, "sam", "SHT-Q", 200)
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 60)
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "collect", 55)
    pick_delivery(db, "sam", "D-1")
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1", delivered={"SHT-Q": 58}, collected={"SHT-Q": 50})
    generate_invoice(db, "sam", "INV-1", "HTL-01", "2027-02-01", "2027-02-28", tax_rate_bps=1000)
    issue_invoice(db, "sam", "INV-1", "2027-03-01")


def test_revenue_balances_and_position(db: Database) -> None:
    from linenloop.billing import mark_overdue
    from linenloop.reports import customer_position, revenue_by_customer

    _delivered_invoice(db)
    revenue = revenue_by_customer(db, "2027-02-01", "2027-02-28")
    assert revenue[0]["customer_code"] == "HTL-01"
    assert revenue[0]["subtotal_cents"] == 58 * 185
    assert revenue[0]["tax_cents"] == 1073  # 10% of 10730, half-up
    assert revenue_by_customer(db, "2027-03-01", "2027-03-31") == []
    position = customer_position(db, "HTL-01")
    assert position["active_contracts"] == 1
    assert position["outstanding_cents"] == 58 * 185 + 1073
    mark_overdue(db, "sam", "2027-04-15")
    balances = customer_balances(db)[0]
    assert balances["overdue_cents"] == balances["outstanding_cents"] > 0


def test_delivery_variance_report(db: Database) -> None:
    from linenloop.reports import delivery_variance

    _delivered_invoice(db)
    rows = {
        (r["item_code"], r["kind"]): r for r in delivery_variance(db, "2027-02-01", "2027-02-28")
    }
    assert rows[("SHT-Q", "deliver")]["variance"] == -2
    assert rows[("SHT-Q", "collect")]["variance"] == -5
    assert delivery_variance(db, "2027-03-01", "2027-03-31") == []


def test_wash_throughput_and_audit_filters(db: Database) -> None:
    from linenloop.laundry import add_batch_line, advance_batch, create_batch
    from linenloop.reports import wash_throughput

    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    receive_stock(db, "sam", "SHT-Q", 50)
    move_stock(db, "sam", "SHT-Q", "plant", "wash", 50)
    create_batch(db, "sam", "W-1", "standard", 100_000)
    add_batch_line(db, "sam", "W-1", "SHT-Q", 50)
    advance_batch(db, "sam", "W-1")
    rows = wash_throughput(db)
    assert rows == [{"program": "standard", "status": "washing", "batches": 1}]
    assert list_audit(db, entity="wash_batch")
    assert list_audit(db, actor="nobody") == []
    assert len(list_audit(db, limit=2)) == 2


def test_customer_statement_ledger(db: Database) -> None:
    from conftest import make_contract, make_customer, make_item
    from linenloop.billing import (
        add_invoice_line,
        generate_invoice,
        issue_invoice,
        record_payment,
    )
    from linenloop.charges import add_charge
    from linenloop.reports import customer_statement

    make_customer(db)
    make_item(db)
    make_contract(db)
    generate_invoice(db, "sam", "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    add_invoice_line(db, "sam", "INV-1", "Rental", 10, 185)
    issue_invoice(db, "sam", "INV-1", "2027-02-01")
    record_payment(db, "sam", "INV-1", 1000, "bank_transfer", "2027-02-05")
    add_charge(db, "sam", "CHG-1", "HTL-01", "SHT-Q", "loss", 2, "2027-02-03")
    statement = customer_statement(db, "HTL-01", "2027-02-01", "2027-02-28")
    entries = statement["entries"]
    assert [e["kind"] for e in entries] == ["invoice", "payment"]
    assert entries[0]["balance_cents"] == 1850
    assert entries[1]["balance_cents"] == 850
    assert statement["closing_balance_cents"] == 850
    assert statement["pending_charges_cents"] == 4800


def test_loss_backlog_expiry_and_utilisation_reports(db: Database) -> None:
    from conftest import make_contract, make_customer, make_item
    from linenloop.contracts import add_contract, set_contract_line, set_contract_status
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )
    from linenloop.inventory import move_stock, receive_stock
    from linenloop.laundry import add_batch_line, create_batch
    from linenloop.reports import (
        contracts_expiring,
        item_loss_rates,
        vehicle_utilisation,
        wash_backlog,
    )
    from linenloop.routes import add_stop, create_route
    from linenloop.vehicles import add_vehicle

    make_customer(db)
    make_item(db, weight_grams=650)
    make_contract(db)
    add_contract(db, "sam", "C-END", "HTL-01", "2026-06-01", ends_on="2027-03-01")
    set_contract_line(db, "sam", "C-END", "SHT-Q", 10)
    set_contract_status(db, "sam", "C-END", "active")
    receive_stock(db, "sam", "SHT-Q", 200)
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 50)
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "collect", 50)
    pick_delivery(db, "sam", "D-1")
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1", collected={"SHT-Q": 45}, damaged={"SHT-Q": 5})
    loss = item_loss_rates(db, "2027-02-01", "2027-02-28")
    assert loss[0]["shortfall"] == 5
    assert loss[0]["shortfall_basis_points"] == 1000
    assert loss[0]["damaged"] == 5
    create_batch(db, "sam", "W-1", "standard", 100_000)
    add_batch_line(db, "sam", "W-1", "SHT-Q", 40)
    backlog = wash_backlog(db)
    assert backlog[0]["pieces"] == 40
    assert backlog[0]["grams"] == 40 * 650
    expiring = contracts_expiring(db, "2027-02-01", within_days=60)
    assert [c["contract_code"] for c in expiring] == ["C-END"]
    assert expiring[0]["days_left"] == 28
    add_vehicle(db, "sam", "VAN-1", "Sprinter", 800_000, 2000)
    plan_delivery(db, "sam", "D-2", "C-1", "2027-02-03")
    add_delivery_line(db, "sam", "D-2", "SHT-Q", "deliver", 30)
    create_route(db, "sam", "R-1", "Wednesday", "2027-02-03", "VAN-1")
    add_stop(db, "sam", "R-1", "D-2")
    utilisation = vehicle_utilisation(db, "2027-02-01", "2027-02-28")
    assert utilisation[0]["vehicle_code"] == "VAN-1"
    assert utilisation[0]["routes"] == 1
    assert utilisation[0]["planned_pieces"] == 30
