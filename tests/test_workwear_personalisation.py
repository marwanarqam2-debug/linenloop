"""Personalisation specs and orders."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import personalisation_orders as orders
from linenloop import personalisation_specs as specs
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.pieces import register_piece
from workwear_seed import CUSTOMER, make_spec, seed_workwear


def test_spec_creation_and_approval(db: Database) -> None:
    seed_workwear(db)
    spec = make_spec(db, approve=False)
    assert spec["status"] == "draft"
    assert spec["colours"] == "NAVY,WHITE"
    with pytest.raises(StateError):  # creator cannot approve own artwork
        specs.set_spec_status(db, ACTOR, "LOGO-1", "active")
    approved = specs.set_spec_status(db, "pat", "LOGO-1", "active")
    assert approved["approved_by"] == "pat"
    with pytest.raises(StateError):
        specs.set_spec_status(db, "pat", "LOGO-1", "active")


def test_spec_validation(db: Database) -> None:
    seed_workwear(db)
    with pytest.raises(ValidationError):  # embroidery text wider than hoop
        specs.add_spec(
            db, ACTOR, "S-1", CUSTOMER, "X", "embroidery", "back", 40, 40, "RED", 11, 100, 100
        )
    with pytest.raises(ValidationError):  # duplicate colour
        specs.add_spec(
            db, ACTOR, "S-2", CUSTOMER, "X", "print", "back", 80, 40, "RED,RED", 0, 100, 100
        )
    with pytest.raises(ValidationError):  # blank colour token
        specs.add_spec(
            db, ACTOR, "S-3", CUSTOMER, "X", "print", "back", 80, 40, "RED,,BLUE", 0, 100, 100
        )
    with pytest.raises(ValidationError):  # negative price
        specs.add_spec(db, ACTOR, "S-4", CUSTOMER, "X", "print", "back", 80, 40, "RED", 0, -1, 100)
    with pytest.raises(ValidationError):  # float cents refused
        specs.add_spec(
            db, ACTOR, "S-5", CUSTOMER, "X", "print", "back", 80, 40, "RED", 0, 100, 10.5
        )  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        specs.add_spec(db, ACTOR, "S-6", CUSTOMER, "X", "spray", "back", 80, 40, "RED", 0, 100, 100)


def test_spec_reprice_draft_only(db: Database) -> None:
    seed_workwear(db)
    make_spec(db, approve=False)
    repriced = specs.reprice_spec(db, ACTOR, "LOGO-1", unit_cents=500)
    assert repriced["unit_cents"] == 500
    assert repriced["setup_cents"] == 2500
    specs.set_spec_status(db, "pat", "LOGO-1", "active")
    with pytest.raises(StateError):
        specs.reprice_spec(db, ACTOR, "LOGO-1", unit_cents=600)
    with pytest.raises(StateError):
        specs.reprice_spec(db, ACTOR, "LOGO-1")


def test_order_lifecycle_and_total(db: Database) -> None:
    seed_workwear(db)
    make_spec(db)  # setup 2500, unit 450
    register_piece(db, ACTOR, "JKT-0001", "JKT-01")
    order = orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    assert order["customer_code"] == CUSTOMER
    assert order["total_cents"] == 0
    orders.add_order_line(
        db, ACTOR, "ORD-1", text_content="Ada", piece_tag="JKT-0001", wearer_code="W-1"
    )
    orders.add_order_line(db, ACTOR, "ORD-1", text_content="Team", quantity=3)
    submitted = orders.set_order_status(db, ACTOR, "ORD-1", "pending_approval")
    assert submitted["garments"] == 4
    assert submitted["total_cents"] == 2500 + 450 * 4
    with pytest.raises(StateError):  # requester cannot approve
        orders.set_order_status(db, ACTOR, "ORD-1", "approved")
    approved = orders.set_order_status(db, "pat", "ORD-1", "approved")
    assert approved["approved_by"] == "pat"
    with pytest.raises(StateError):  # cannot skip production
        orders.set_order_status(db, ACTOR, "ORD-1", "completed", completed_on="2027-01-20")
    orders.set_order_status(db, ACTOR, "ORD-1", "in_production")
    with pytest.raises(StateError):  # completion date required
        orders.set_order_status(db, ACTOR, "ORD-1", "completed")
    done = orders.set_order_status(db, ACTOR, "ORD-1", "completed", completed_on="2027-01-25")
    assert done["status"] == "completed"
    assert done["completed_on"] == "2027-01-25"
    assert done["total_cents"] == 4300


def test_order_line_rules(db: Database) -> None:
    seed_workwear(db)
    make_spec(db)
    register_piece(db, ACTOR, "JKT-0001", "JKT-01")
    orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    with pytest.raises(ValidationError):  # text longer than spec capacity
        orders.add_order_line(db, ACTOR, "ORD-1", text_content="x" * 21)
    with pytest.raises(ValidationError):  # named piece is one garment
        orders.add_order_line(
            db, ACTOR, "ORD-1", text_content="Ada", piece_tag="JKT-0001", quantity=2
        )
    with pytest.raises(ValidationError):  # no text and no logo
        orders.add_order_line(db, ACTOR, "ORD-1", quantity=2)
    orders.add_order_line(db, ACTOR, "ORD-1", text_content="Ada", piece_tag="JKT-0001")
    orders.create_order(db, ACTOR, "ORD-2", "LOGO-1", "JKT-01", "2027-02-01")
    with pytest.raises(ConflictError):  # piece already on an open order
        orders.add_order_line(db, ACTOR, "ORD-2", text_content="Ada", piece_tag="JKT-0001")
    orders.set_order_status(db, ACTOR, "ORD-1", "cancelled", reason="changed mind")
    # Cancelled order frees the piece.
    orders.add_order_line(db, ACTOR, "ORD-2", text_content="Ada", piece_tag="JKT-0001")
    with pytest.raises(StateError):  # lines only in draft
        orders.set_order_status(db, ACTOR, "ORD-2", "pending_approval")
        orders.add_order_line(db, ACTOR, "ORD-2", text_content="More")


def test_order_wearer_customer_match(db: Database) -> None:
    from conftest import make_customer
    from linenloop.uniforms import add_wearer

    seed_workwear(db)
    make_spec(db)
    make_customer(db, code="OTH-1", name="Other", kind="other")
    add_wearer(db, ACTOR, "W-9", "OTH-1", "Ola")
    orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    with pytest.raises(StateError):
        orders.add_order_line(db, ACTOR, "ORD-1", text_content="Ola", wearer_code="W-9")


def test_order_reject_and_cancel_reasons(db: Database) -> None:
    seed_workwear(db)
    make_spec(db)
    orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    with pytest.raises(StateError):  # empty order cannot submit
        orders.set_order_status(db, ACTOR, "ORD-1", "pending_approval")
    orders.add_order_line(db, ACTOR, "ORD-1", text_content="Ada")
    orders.set_order_status(db, ACTOR, "ORD-1", "pending_approval")
    with pytest.raises(ValidationError):
        orders.set_order_status(db, "pat", "ORD-1", "rejected")
    rejected = orders.set_order_status(db, "pat", "ORD-1", "rejected", reason="logo colours wrong")
    assert rejected["decision_reason"] == "logo colours wrong"
    with pytest.raises(StateError):
        orders.set_order_status(db, ACTOR, "ORD-1", "cancelled", reason="x")


def test_logo_only_spec_needs_logo_ref(db: Database) -> None:
    seed_workwear(db)
    specs.add_spec(
        db,
        ACTOR,
        "LOGO-2",
        CUSTOMER,
        "Back print",
        "print",
        "back",
        200,
        100,
        "WHITE",
        0,
        1000,
        300,
    )
    specs.set_spec_status(db, "pat", "LOGO-2", "active")
    with pytest.raises(ValidationError):
        orders.create_order(db, ACTOR, "ORD-1", "LOGO-2", "JKT-01", "2027-02-01")
    order = orders.create_order(
        db, ACTOR, "ORD-1", "LOGO-2", "JKT-01", "2027-02-01", logo_ref="artwork/forge-v3"
    )
    assert order["logo_ref"] == "artwork/forge-v3"
    orders.add_order_line(db, ACTOR, "ORD-1", quantity=10)
    submitted = orders.set_order_status(db, ACTOR, "ORD-1", "pending_approval")
    assert submitted["total_cents"] == 1000 + 300 * 10


def test_spec_retire_blocked_by_open_order(db: Database) -> None:
    seed_workwear(db)
    make_spec(db)
    orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    with pytest.raises(ConflictError):
        specs.set_spec_status(db, ACTOR, "LOGO-1", "retired")
    orders.set_order_status(db, ACTOR, "ORD-1", "cancelled", reason="no longer needed")
    assert specs.set_spec_status(db, ACTOR, "LOGO-1", "retired")["status"] == "retired"
    with pytest.raises(StateError):  # retired spec takes no orders
        orders.create_order(db, ACTOR, "ORD-2", "LOGO-1", "JKT-01", "2027-02-01")


def test_order_backlog_and_spend(db: Database) -> None:
    seed_workwear(db)
    make_spec(db)
    orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    orders.add_order_line(db, ACTOR, "ORD-1", text_content="Ada", quantity=2)
    orders.set_order_status(db, ACTOR, "ORD-1", "pending_approval")
    orders.set_order_status(db, "pat", "ORD-1", "approved")
    backlog = orders.order_backlog(db, "2027-02-11")
    assert [(row["code"], row["days_late"]) for row in backlog] == [("ORD-1", 10)]
    spend = orders.customer_personalisation_spend(db, CUSTOMER)
    assert spend["committed_cents"] == 2500 + 450 * 2
    assert spend["by_status"] == [{"status": "approved", "orders": 1, "total_cents": 3400}]
    assert [row["code"] for row in orders.list_orders(db, status="approved")] == ["ORD-1"]
