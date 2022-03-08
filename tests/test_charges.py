from pathlib import Path

import pytest

from linenloop.charges import (
    add_charge,
    dispute_charge,
    generate_charges,
    list_charges,
    reinstate_charge,
    waive_charge,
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
from linenloop.errors import StateError, ValidationError
from linenloop.inventory import customer_stock, move_stock, receive_stock
from linenloop.items import add_item


@pytest.fixture()
def delivered(db: Database) -> None:
    """A delivered route: 100 planned collected, 92 actually collected."""
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01")
    set_contract_line(db, "sam", "C-1", "SHT-Q", 100)
    set_contract_status(db, "sam", "C-1", "active")
    receive_stock(db, "sam", "SHT-Q", 200)
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "collect", 100)
    pick_delivery(db, "sam", "D-1")
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1", collected={"SHT-Q": 92})


def test_generate_loss_charge_from_shortfall(db: Database, delivered: None) -> None:
    result = generate_charges(db, "sam", "D-1")
    assert len(result["created"]) == 1
    charge = result["created"][0]
    assert charge["kind"] == "loss"
    assert charge["quantity"] == 8
    assert charge["unit_cents"] == 2400
    assert charge["amount_cents"] == 8 * 2400
    assert charge["status"] == "pending"
    assert charge["incurred_on"] == "2027-02-01"


def test_tolerance_absorbs_small_shortfalls(db: Database, delivered: None) -> None:
    result = generate_charges(db, "sam", "D-1", tolerance=10)
    assert result["created"] == []
    assert list_charges(db, "HTL-01") == []


def test_regeneration_updates_pending_and_respects_tolerance(db: Database, delivered: None) -> None:
    generate_charges(db, "sam", "D-1")
    result = generate_charges(db, "sam", "D-1", tolerance=3)
    assert result["created"] == []
    assert result["updated"][0]["quantity"] == 5
    generate_charges(db, "sam", "D-1", tolerance=10)
    assert list_charges(db, "HTL-01") == []


def test_waived_charge_is_skipped_on_regeneration(db: Database, delivered: None) -> None:
    generate_charges(db, "sam", "D-1")
    code = list_charges(db, "HTL-01")[0]["code"]
    waive_charge(db, "sam", code, "found in the annex")
    result = generate_charges(db, "sam", "D-1")
    assert [c["code"] for c in result["skipped"]] == [code]
    assert list_charges(db, "HTL-01", status="pending") == []


def test_dispute_and_reinstate(db: Database, delivered: None) -> None:
    generate_charges(db, "sam", "D-1")
    code = list_charges(db, "HTL-01")[0]["code"]
    assert dispute_charge(db, "sam", code, "customer querying")["status"] == "disputed"
    assert reinstate_charge(db, "sam", code)["status"] == "pending"
    with pytest.raises(StateError):
        reinstate_charge(db, "sam", code)


def test_manual_charge_defaults_and_damage_rule(db: Database, delivered: None) -> None:
    loss = add_charge(db, "sam", "CH-1", "HTL-01", "SHT-Q", "loss", 2, "2027-02-15")
    assert loss["amount_cents"] == 2 * 2400
    with pytest.raises(ValidationError):
        add_charge(db, "sam", "CH-2", "HTL-01", "SHT-Q", "damage", 1, "2027-02-15")
    damage = add_charge(
        db, "sam", "CH-2", "HTL-01", "SHT-Q", "damage", 3, "2027-02-15", unit_cents=600
    )
    assert damage["amount_cents"] == 1800


def test_generate_requires_delivered_delivery(db: Database, delivered: None) -> None:
    plan_delivery(db, "sam", "D-2", "C-1", "2027-02-03")
    with pytest.raises(StateError):
        generate_charges(db, "sam", "D-2")
    assert customer_stock(db, "HTL-01")[0]["quantity"] == 8


def test_damaged_pieces_go_to_repair_and_generate_damage_charge(db: Database) -> None:
    from linenloop.inventory import stock_summary

    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_contract(db, "sam", "C-1", "HTL-01", "2027-01-01")
    set_contract_line(db, "sam", "C-1", "SHT-Q", 100)
    set_contract_status(db, "sam", "C-1", "active")
    receive_stock(db, "sam", "SHT-Q", 100)
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    plan_delivery(db, "sam", "D-9", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-9", "SHT-Q", "collect", 100)
    pick_delivery(db, "sam", "D-9")
    dispatch_delivery(db, "sam", "D-9")
    with pytest.raises(ValidationError):
        complete_delivery(db, "sam", "D-9", collected={"SHT-Q": 90}, damaged={"SHT-Q": 91})
    complete_delivery(db, "sam", "D-9", collected={"SHT-Q": 100}, damaged={"SHT-Q": 4})
    summary = stock_summary(db, "SHT-Q")[0]
    assert summary["wash"] == 96
    assert summary["repair"] == 4
    with pytest.raises(ValidationError):
        generate_charges(db, "sam", "D-9")  # damage needs an explicit unit price
    result = generate_charges(db, "sam", "D-9", damage_unit_cents=600)
    assert len(result["created"]) == 1
    assert result["created"][0]["kind"] == "damage"
    assert result["created"][0]["amount_cents"] == 4 * 600


def test_charge_cli_round_trip(tmp_path: Path) -> None:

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
                "item",
                "add",
                "--code",
                "SHT-Q",
                "--name",
                "Sheet",
                "--category",
                "sheet",
                "--rental",
                "1.85",
                "--replacement",
                "24.00",
            ]
        )
        == 0
    )
    assert (
        main(
            [
                *base,
                "charge",
                "add",
                "--code",
                "CH-1",
                "--customer",
                "HTL-01",
                "--item",
                "SHT-Q",
                "--kind",
                "loss",
                "--quantity",
                "2",
                "--incurred-on",
                "2027-02-15",
            ]
        )
        == 0
    )
    assert main([*base, "charge", "list", "--customer", "HTL-01", "--status", "pending"]) == 0
    assert main([*base, "charge", "dispute", "CH-1", "--reason", "querying"]) == 0
    assert main([*base, "charge", "reinstate", "CH-1"]) == 0
    assert main([*base, "charge", "waive", "CH-1", "--reason", "found"]) == 0
    assert main([*base, "charge", "show", "CH-1"]) == 0


def test_invoice_picks_up_pending_charges_and_void_releases_them(
    db: Database, delivered: None
) -> None:
    from linenloop.billing import generate_invoice, list_invoice_lines, void_invoice
    from linenloop.charges import get_charge

    generate_charges(db, "sam", "D-1")  # 8 lost sheets at 2400 = 19200
    dispute_code = add_charge(db, "sam", "CH-D", "HTL-01", "SHT-Q", "loss", 1, "2027-02-10")["code"]
    dispute_charge(db, "sam", dispute_code, "querying")
    invoice = generate_invoice(db, "sam", "INV-1", "HTL-01", "2027-02-01", "2027-02-28")
    assert invoice["total_cents"] == 19200
    descriptions = [line["description"] for line in list_invoice_lines(db, "INV-1")]
    assert any("Loss charge" in d for d in descriptions)
    charge = list_charges(db, "HTL-01", status="invoiced")[0]
    assert charge["invoice_id"] == invoice["id"]
    # The disputed charge was skipped and stays disputed.
    assert get_charge(db, dispute_code)["status"] == "disputed"
    void_invoice(db, "sam", "INV-1")
    released = get_charge(db, charge["code"])
    assert released["status"] == "pending"
    assert released["invoice_id"] is None
