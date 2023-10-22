"""ABC pools, exact allocation reconciliation, ABC vs simple margin."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import abc_costing, abc_reports
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError

PERIOD = ("2027-02-01", "2027-02-28")


def _customers(db: Database) -> None:
    make_customer(db)
    make_customer(db, code="HTL-02", name="Second Hotel")
    make_customer(db, code="HTL-03", name="Third Hotel")


def _pool(db: Database, total: int = 300001) -> None:
    abc_costing.create_cost_pool(
        db, ACTOR, "WASH", "Wash hall overhead", "wash_cycles", *PERIOD, total
    )


def test_allocation_reconciles_to_the_cent(db: Database) -> None:
    _customers(db)
    _pool(db)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-01", 2)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-02", 1)
    result = abc_costing.allocate_pool(db, ACTOR, "WASH")
    assert result["difference_cents"] == 0
    allocations = {row["customer_code"]: row["allocated_cents"] for row in result["allocations"]}
    # 300001 split 2:1 -> 200001 / 100000, largest remainder takes the cent.
    assert allocations == {"HTL-01": 200001, "HTL-02": 100000}
    reconciliation = abc_costing.pool_reconciliation(db, "WASH")
    assert reconciliation["reconciled"] is True
    assert reconciliation["allocated_cents"] == 300001


def test_three_way_split_and_credit_pool(db: Database) -> None:
    _customers(db)
    abc_costing.create_cost_pool(db, ACTOR, "POOL", "Pool", "manual", *PERIOD, 10001)
    for code in ("HTL-01", "HTL-02", "HTL-03"):
        abc_costing.set_driver_quantity(db, ACTOR, "POOL", "customer", code, 1)
    abc_costing.allocate_pool(db, ACTOR, "POOL")
    amounts = sorted(row["allocated_cents"] for row in abc_costing.list_allocations(db, "POOL"))
    assert amounts == [3333, 3334, 3334]
    abc_costing.create_cost_pool(db, ACTOR, "CREDIT", "Rebate pool", "manual", *PERIOD, -10001)
    for code in ("HTL-01", "HTL-02", "HTL-03"):
        abc_costing.set_driver_quantity(db, ACTOR, "CREDIT", "customer", code, 1)
    result = abc_costing.allocate_pool(db, ACTOR, "CREDIT")
    assert result["difference_cents"] == 0
    assert sum(row["allocated_cents"] for row in result["allocations"]) == -10001


def test_driver_change_reopens_allocated_pool(db: Database) -> None:
    _customers(db)
    _pool(db, total=90000)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-01", 1)
    abc_costing.allocate_pool(db, ACTOR, "WASH")
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-02", 2)
    pool = abc_costing.get_cost_pool(db, "WASH")
    assert pool["status"] == "open"
    assert abc_costing.list_allocations(db, "WASH") == []
    result = abc_costing.allocate_pool(db, ACTOR, "WASH")
    amounts = {row["customer_code"]: row["allocated_cents"] for row in result["allocations"]}
    assert amounts == {"HTL-01": 30000, "HTL-02": 60000}
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-02", 0)
    assert [row["customer_code"] for row in abc_costing.list_driver_quantities(db, "WASH")] == [
        "HTL-01"
    ]


def test_close_freezes_pool(db: Database) -> None:
    _customers(db)
    _pool(db, total=1000)
    with pytest.raises(StateError, match="allocate before closing"):
        abc_costing.close_cost_pool(db, ACTOR, "WASH")
    with pytest.raises(StateError, match="no driver quantities"):
        abc_costing.allocate_pool(db, ACTOR, "WASH")
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-01", 1)
    abc_costing.allocate_pool(db, ACTOR, "WASH")
    closed = abc_costing.close_cost_pool(db, ACTOR, "WASH")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="closed"):
        abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-02", 1)
    with pytest.raises(StateError, match="closed"):
        abc_costing.allocate_pool(db, ACTOR, "WASH")


def _invoice(db: Database, code: str, customer_code: str, subtotal: int) -> None:
    # Raw insert: generating an invoice needs delivered lines; the ABC
    # report only reads invoiced revenue, which is the state seeded here.
    customer = db.query_one("SELECT id FROM customers WHERE code = ?", (customer_code,))
    assert customer is not None
    with db.write():
        db.execute(
            "INSERT INTO invoices (code, customer_id, period_start, period_end, status,"
            " subtotal_cents, tax_cents, total_cents, issued_on, created_at)"
            " VALUES (?, ?, ?, ?, 'issued', ?, 0, ?, '2027-02-15', '2027-02-15')",
            (code, customer["id"], *PERIOD, subtotal, subtotal),
        )


def test_abc_vs_simple_profitability_exact(db: Database) -> None:
    _customers(db)
    _invoice(db, "INV-1", "HTL-01", 1000000)
    _invoice(db, "INV-2", "HTL-02", 500000)
    _pool(db)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-01", 2)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-02", 1)
    abc_costing.allocate_pool(db, ACTOR, "WASH")
    rows = {row["customer_code"]: row for row in abc_reports.abc_profitability(db, *PERIOD)}
    first = rows["HTL-01"]
    assert first["simple_contribution_cents"] == 1000000
    assert first["simple_margin_bps"] == 10000
    assert first["abc_allocated_cents"] == 200001
    assert first["abc_profit_cents"] == 799999
    assert first["abc_margin_bps"] == 7999
    assert rows["HTL-02"]["abc_profit_cents"] == 400000
    assert rows["HTL-02"]["abc_margin_bps"] == 8000
    reconciliation = abc_reports.abc_reconciliation(db, *PERIOD)
    assert reconciliation["all_reconciled"] is True
    assert reconciliation["total_pool_cents"] == 300001
    assert reconciliation["difference_cents"] == 0


def test_contract_allocations_roll_up_to_customer(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)
    _invoice(db, "INV-1", "HTL-01", 100000)
    abc_costing.create_cost_pool(
        db, ACTOR, "DEL", "Delivery overhead", "deliveries", *PERIOD, 12345
    )
    abc_costing.set_driver_quantity(db, ACTOR, "DEL", "contract", "C-1", 7)
    abc_costing.allocate_pool(db, ACTOR, "DEL")
    rows = abc_reports.abc_profitability(db, *PERIOD)
    assert rows[0]["abc_allocated_cents"] == 12345
    assert rows[0]["abc_profit_cents"] == 87655
    contracts = abc_reports.contract_abc_profitability(db, *PERIOD)
    assert contracts == [
        {
            "contract_code": "C-1",
            "customer_code": "HTL-01",
            "abc_allocated_cents": 12345,
            "pools": 1,
        }
    ]


def test_allocated_customer_without_revenue_still_shown(db: Database) -> None:
    _customers(db)
    _pool(db, total=5000)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-03", 1)
    abc_costing.allocate_pool(db, ACTOR, "WASH")
    rows = abc_reports.abc_profitability(db, *PERIOD)
    assert len(rows) == 1
    assert rows[0]["customer_code"] == "HTL-03"
    assert rows[0]["abc_profit_cents"] == -5000
    assert rows[0]["abc_margin_bps"] is None


def test_derive_driver_quantities_contracts_and_refusals(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)
    abc_costing.create_cost_pool(db, ACTOR, "ADMIN", "Account admin", "contracts", *PERIOD, 10000)
    derived = abc_costing.derive_driver_quantities(db, ACTOR, "ADMIN")
    assert derived["subjects_recorded"] == 1
    assert derived["quantities"][0]["customer_code"] == "HTL-01"
    assert derived["quantities"][0]["quantity"] == 1
    abc_costing.create_cost_pool(db, ACTOR, "KG", "Energy", "kilograms", *PERIOD, 10000)
    with pytest.raises(ValidationError, match="no operational source"):
        abc_costing.derive_driver_quantities(db, ACTOR, "KG")
    abc_costing.create_cost_pool(db, ACTOR, "PCS", "Handling", "pieces", *PERIOD, 10000)
    with pytest.raises(Exception, match="no pieces activity"):
        abc_costing.derive_driver_quantities(db, ACTOR, "PCS")


def test_pool_validation_and_listing(db: Database) -> None:
    with pytest.raises(ValidationError, match="driver kind"):
        abc_costing.create_cost_pool(db, ACTOR, "X", "X", "vibes", *PERIOD, 100)
    with pytest.raises(ValidationError, match="period end"):
        abc_costing.create_cost_pool(db, ACTOR, "X", "X", "manual", "2027-02-28", "2027-02-01", 100)
    _pool(db, total=100)
    assert [row["code"] for row in abc_costing.list_cost_pools(db, status="open")] == ["WASH"]


def test_reconciliation_unallocated_pool(db: Database) -> None:
    _pool(db, total=777)
    report = abc_reports.abc_reconciliation(db, *PERIOD)
    assert report["all_reconciled"] is False
    assert report["difference_cents"] == 777


def test_abc_summary_flags_hidden_loss_makers(db: Database) -> None:
    _customers(db)
    _invoice(db, "INV-1", "HTL-01", 100000)
    _pool(db, total=150000)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-01", 1)
    abc_costing.allocate_pool(db, ACTOR, "WASH")
    summary = abc_reports.abc_summary(db, *PERIOD)
    assert summary["all_reconciled"] is True
    assert summary["abc_loss_makers"] == ["HTL-01"]
    assert summary["simple_profitable_abc_loss"] == ["HTL-01"]


def test_copy_driver_quantities(db: Database) -> None:
    _customers(db)
    _pool(db, total=90000)
    abc_costing.set_driver_quantity(db, ACTOR, "WASH", "customer", "HTL-01", 2)
    abc_costing.create_cost_pool(
        db, ACTOR, "WASH2", "Next month", "wash_cycles", "2027-03-01", "2027-03-31", 99000
    )
    copied = abc_costing.copy_driver_quantities(db, ACTOR, "WASH", "WASH2")
    assert copied["subjects_copied"] == 1
    assert copied["quantities"][0]["quantity"] == 2
    with pytest.raises(StateError, match="already has driver"):
        abc_costing.copy_driver_quantities(db, ACTOR, "WASH", "WASH2")
