"""Approval requests: quorum, apply hooks, expiry, withdrawal."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_chemco, make_customer, make_plant
from linenloop import approval_decisions, approvals, purchase_orders, sod, workflow_seed
from linenloop.contracts import add_contract
from linenloop.credit import assess_credit
from linenloop.customers import get_customer
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.renewals import get_renewal, propose_renewal
from linenloop.staff import add_staff


def draft_order(db: Database, code: str = "PO-1", quantity: int = 4) -> None:
    make_plant(db)
    make_chemco(db)
    purchase_orders.create_purchase_order(db, ACTOR, code, "CHEMCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, code, "ALK-25L", quantity)


def test_purchase_approval_applies_through_domain(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    draft_order(db)
    request = approvals.request_approval(db, "pat", "APR-1", "purchase", "PO-1", reason="restock")
    # Amount defaults to the order total; small band needs one approver.
    assert request["amount_cents"] == 20000
    assert request["policy_code"] == "PUR-SMALL"
    assert request["required_approvals"] == 1
    assert request["status"] == "pending"
    decided = approval_decisions.decide(db, "jo", "APR-1", "approve", note="go")
    assert decided["status"] == "approved"
    assert decided["applied"] == 1
    assert decided["apply_detail"] == "purchase order PO-1 approved"
    assert purchase_orders.get_purchase_order(db, "PO-1")["status"] == "approved"
    assert purchase_orders.get_purchase_order(db, "PO-1")["approved_by"] == "jo"
    with pytest.raises(StateError, match="already approved"):
        approval_decisions.decide(db, "kim", "APR-1", "approve")


def test_quorum_needs_distinct_approvers(db: Database) -> None:
    approvals.request_approval(
        db, ACTOR, "APR-1", "general", "GEN-1", amount_cents=500, required_approvals=2
    )
    first = approval_decisions.decide(db, "pat", "APR-1", "approve")
    assert first["status"] == "pending"
    assert first["approvals"] == 1
    with pytest.raises(ConflictError, match="already decided"):
        approval_decisions.decide(db, "pat", "APR-1", "approve")
    second = approval_decisions.decide(db, "jo", "APR-1", "approve")
    assert second["status"] == "approved"
    assert second["applied"] == 0
    assert "general approvals apply no outcome" in second["apply_detail"]


def test_single_rejection_vetoes(db: Database) -> None:
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1", required_approvals=3)
    approval_decisions.decide(db, "pat", "APR-1", "approve")
    rejected = approval_decisions.decide(db, "jo", "APR-1", "reject", note="too dear")
    assert rejected["status"] == "rejected"
    assert rejected["rejections"] == 1
    assert rejected["decided_at"] is not None


def test_requester_cannot_decide_own_in_strict_mode(db: Database) -> None:
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1")
    with pytest.raises(StateError, match="strict mode"):
        approval_decisions.decide(db, ACTOR, "APR-1", "approve")
    sod.set_strict_actor_mode(db, ACTOR, False)
    decided = approval_decisions.decide(db, ACTOR, "APR-1", "approve")
    assert decided["status"] == "approved"


def test_order_creator_blocked_by_sod_even_when_not_requester(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    draft_order(db)
    approvals.request_approval(db, "pat", "APR-1", "purchase", "PO-1")
    with pytest.raises(StateError, match="segregation of duties"):
        approval_decisions.decide(db, ACTOR, "APR-1", "approve")
    # No decision was recorded for the blocked attempt.
    assert approvals.get_request(db, "APR-1")["decisions"] == []


def test_apply_failure_recorded_not_lost(db: Database) -> None:
    draft_order(db)
    approvals.request_approval(db, "pat", "APR-1", "purchase", "PO-1")
    purchase_orders.cancel_purchase_order(db, ACTOR, "PO-1", "changed mind")
    decided = approval_decisions.decide(db, "jo", "APR-1", "approve")
    assert decided["status"] == "approved"
    assert decided["applied"] == 0
    assert decided["apply_detail"].startswith("apply failed:")


def test_credit_approval_applies_recommended_limit(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    make_customer(db, credit_limit_cents=100000)
    assessment = assess_credit(db, ACTOR, "CR-1", "HTL-01", "2027-01-05")
    request = approvals.request_approval(db, "pat", "APR-1", "credit", "CR-1")
    assert request["amount_cents"] == assessment["recommended_limit_cents"]
    # The assessor cannot be the applying approver (SoD block).
    with pytest.raises(StateError, match="segregation of duties"):
        approval_decisions.decide(db, ACTOR, "APR-1", "approve")
    decided = approval_decisions.decide(db, "jo", "APR-1", "approve")
    assert decided["applied"] == 1
    assert (
        get_customer(db, "HTL-01")["credit_limit_cents"] == (assessment["recommended_limit_cents"])
    )


def test_contract_approval_records_only(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    make_customer(db)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", ends_on="2027-12-31")
    propose_renewal(db, ACTOR, "REN-1", "C-1", "C-2", price_change_bps=300)
    add_staff(db, ACTOR, "jo", "Jo", "supervisor")
    request = approvals.request_approval(
        db, "pat", "APR-1", "contract", "REN-1", amount_cents=500000
    )
    assert request["required_role"] == "supervisor"
    with pytest.raises(StateError, match="needs a supervisor"):
        approval_decisions.decide(db, "kim", "APR-1", "approve")
    decided = approval_decisions.decide(db, "jo", "APR-1", "approve")
    assert decided["status"] == "approved"
    assert decided["applied"] == 0
    assert "recorded only" in decided["apply_detail"]
    # The renewal itself is untouched until decided with a successor code.
    assert get_renewal(db, "REN-1")["status"] == "proposed"


def request_general(db: Database, expires_on: str) -> None:
    approvals.request_approval(
        db,
        ACTOR,
        "APR-1",
        "general",
        "GEN-1",
        expires_on=expires_on,
        requested_at="2027-01-01T09:00",
    )


def delegate_boss(db: Database, scope: str, max_amount_cents: int) -> None:
    from linenloop import delegation

    delegation.create_delegation(
        db,
        ACTOR,
        "DEL-1",
        "boss",
        "pat",
        "2026-01-01",
        "2027-12-31",
        scope=scope,
        max_amount_cents=max_amount_cents,
    )


def test_request_validation(db: Database) -> None:
    with pytest.raises(NotFoundError, match="no such purchase entity"):
        approvals.request_approval(db, ACTOR, "APR-1", "purchase", "PO-404")
    with pytest.raises(ValidationError, match="approval kind"):
        approvals.request_approval(db, ACTOR, "APR-1", "invoice", "INV-1")
    with pytest.raises(ValidationError, match="amount"):
        approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1", amount_cents=-1)
    with pytest.raises(ConflictError, match="expiry"):
        request_general(db, expires_on="2026-12-31")
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1")
    with pytest.raises(ConflictError, match="pending request APR-1"):
        approvals.request_approval(db, "pat", "APR-2", "general", "GEN-1")
    with pytest.raises(ConflictError, match="already exists"):
        approvals.request_approval(db, "pat", "APR-1", "general", "GEN-2")
    with pytest.raises(NotFoundError, match="workflow instance"):
        approvals.request_approval(db, ACTOR, "APR-3", "general", "GEN-3", instance_code="WI-404")


def test_withdraw_and_expire(db: Database) -> None:
    request_general(db, expires_on="2027-01-10")
    with pytest.raises(StateError, match="only the requester"):
        approval_decisions.withdraw(db, "pat", "APR-1")
    with pytest.raises(StateError, match="expired on 2027-01-10"):
        approval_decisions.decide(db, "pat", "APR-1", "approve", decided_at="2027-01-11T09:00")
    sweep = approval_decisions.expire_overdue(db, ACTOR, "2027-01-11")
    assert sweep == {"as_of": "2027-01-11", "expired": ["APR-1"]}
    assert approval_decisions.expire_overdue(db, ACTOR, "2027-01-12")["expired"] == []
    approvals.request_approval(db, ACTOR, "APR-2", "general", "GEN-2")
    withdrawn = approval_decisions.withdraw(db, ACTOR, "APR-2", "duplicate")
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError, match="already withdrawn"):
        approval_decisions.withdraw(db, ACTOR, "APR-2")


def test_list_requests_filters(db: Database) -> None:
    approvals.request_approval(
        db, ACTOR, "APR-1", "general", "GEN-1", requested_at="2027-01-01T09:00"
    )
    approvals.request_approval(
        db, "pat", "APR-2", "general", "GEN-2", requested_at="2027-01-02T09:00"
    )
    approval_decisions.decide(db, "jo", "APR-1", "approve")
    assert [r["code"] for r in approvals.list_requests(db, status="pending")] == ["APR-2"]
    assert [r["code"] for r in approvals.list_requests(db, requested_by="pat")] == ["APR-2"]
    approved = approvals.list_requests(db, status="approved")
    assert approved[0]["approvals"] == 1
    with pytest.raises(ValidationError, match="status"):
        approvals.list_requests(db, status="maybe")


def test_delegate_inherits_delegator_role_for_decision(db: Database) -> None:

    workflow_seed.seed_workflows(db, ACTOR)
    make_customer(db)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", ends_on="2027-12-31")
    propose_renewal(db, ACTOR, "REN-1", "C-1", "C-2")
    add_staff(db, ACTOR, "boss", "Boss", "supervisor")
    delegate_boss(db, scope="contract", max_amount_cents=600000)
    approvals.request_approval(db, ACTOR, "APR-1", "contract", "REN-1", amount_cents=500000)
    # Pat is not a supervisor, but exercises boss's authority.
    decided = approval_decisions.decide(db, "pat", "APR-1", "approve", on_behalf_of="boss")
    assert decided["status"] == "approved"
    assert decided["decisions"][0]["on_behalf_of"] == "boss"


def test_delegation_cap_blocks_decision(db: Database) -> None:

    delegate_boss(db, scope="general", max_amount_cents=100)
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1", amount_cents=500)
    with pytest.raises(StateError, match="no delegation"):
        approval_decisions.decide(db, "pat", "APR-1", "approve", on_behalf_of="boss")
