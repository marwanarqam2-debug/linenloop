"""Delegation windows, caps, cycles and chain resolution."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import approval_decisions, approvals, delegation
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.staff import add_staff


def make(db: Database, code: str, delegator: str, delegate: str, **kwargs: object) -> None:
    delegation.create_delegation(
        db,
        ACTOR,
        code,
        delegator,
        delegate,
        str(kwargs.pop("starts_on", "2027-01-01")),
        str(kwargs.pop("ends_on", "2027-01-31")),
        **kwargs,  # type: ignore[arg-type]
    )


def test_create_and_active_windows(db: Database) -> None:
    make(db, "DEL-1", "boss", "pat", scope="purchase", max_amount_cents=50000, reason="holiday")
    row = delegation.get_delegation(db, "DEL-1")
    assert row["status"] == "active"
    assert row["max_amount_cents"] == 50000
    assert [r["code"] for r in delegation.active_delegates(db, "boss", "2027-01-15")] == ["DEL-1"]
    assert delegation.active_delegates(db, "boss", "2027-02-01") == []
    assert [r["code"] for r in delegation.delegations_held(db, "pat", "2027-01-15")] == ["DEL-1"]
    assert [r["code"] for r in delegation.list_delegations(db, person="pat")] == ["DEL-1"]


def test_create_validation(db: Database) -> None:
    with pytest.raises(ValidationError, match="themselves"):
        make(db, "DEL-1", "boss", "boss")
    with pytest.raises(ValidationError, match="scope"):
        make(db, "DEL-1", "boss", "pat", scope="invoices")
    with pytest.raises(ValidationError, match="period end"):
        make(db, "DEL-1", "boss", "pat", starts_on="2027-02-01", ends_on="2027-01-01")
    make(db, "DEL-1", "boss", "pat", scope="purchase")
    with pytest.raises(ConflictError, match="already delegates"):
        make(db, "DEL-2", "boss", "pat", scope="all", starts_on="2026-01-01", ends_on="2027-12-31")
    # A non-overlapping renewal of the same pair is fine.
    make(db, "DEL-3", "boss", "pat", scope="purchase", starts_on="2027-02-01", ends_on="2027-02-28")


def test_reverse_and_longer_cycles_refused(db: Database) -> None:
    make(db, "DEL-1", "boss", "pat", scope="purchase")
    with pytest.raises(ConflictError, match="cycle"):
        make(db, "DEL-2", "pat", "boss", scope="purchase")
    # A different scope back is not a cycle for purchase authority.
    make(db, "DEL-2", "pat", "boss", scope="credit")
    make(db, "DEL-3", "pat", "jo", scope="purchase")
    with pytest.raises(ConflictError, match="cycle"):
        make(db, "DEL-4", "jo", "boss", scope="purchase")
    # After the window, the same edges no longer overlap.
    make(db, "DEL-5", "jo", "boss", scope="purchase", starts_on="2027-03-01", ends_on="2027-03-31")


def test_can_act_for_scope_cap_and_date(db: Database) -> None:
    make(db, "DEL-1", "boss", "pat", scope="purchase", max_amount_cents=50000)
    verdict = delegation.can_act_for(db, "pat", "boss", "purchase", 50000, "2027-01-15")
    assert verdict == {"allowed": True, "chain": ["boss"], "via": "delegation"}
    assert not delegation.can_act_for(db, "pat", "boss", "purchase", 50001, "2027-01-15")["allowed"]
    assert not delegation.can_act_for(db, "pat", "boss", "credit", 100, "2027-01-15")["allowed"]
    assert not delegation.can_act_for(db, "pat", "boss", "purchase", 100, "2027-02-15")["allowed"]
    assert delegation.can_act_for(db, "boss", "boss", "purchase", 10**9, "2027-01-15") == {
        "allowed": True,
        "chain": [],
        "via": "self",
    }


def test_chain_resolution_narrows_and_caps_depth(db: Database) -> None:
    make(db, "DEL-1", "boss", "pat", scope="all", max_amount_cents=100000)
    make(db, "DEL-2", "pat", "jo", scope="purchase", max_amount_cents=40000)
    make(db, "DEL-3", "jo", "kim", scope="purchase")
    verdict = delegation.can_act_for(db, "kim", "boss", "purchase", 30000, "2027-01-15")
    assert verdict["allowed"] is True
    assert verdict["chain"] == ["boss", "pat", "jo"]
    # The middle link's cap binds the whole chain.
    assert not delegation.can_act_for(db, "kim", "boss", "purchase", 50000, "2027-01-15")["allowed"]
    # Depth four is beyond the cap even though every link is live.
    make(db, "DEL-4", "kim", "lee", scope="purchase")
    assert not delegation.can_act_for(db, "lee", "boss", "purchase", 100, "2027-01-15")["allowed"]
    assert delegation.can_act_for(db, "lee", "pat", "purchase", 100, "2027-01-15")["allowed"]


def test_revoke_ends_authority(db: Database) -> None:
    make(db, "DEL-1", "boss", "pat")
    revoked = delegation.revoke_delegation(db, ACTOR, "DEL-1", "back early")
    assert revoked["status"] == "revoked"
    assert not delegation.can_act_for(db, "pat", "boss", "general", 1, "2027-01-15")["allowed"]
    with pytest.raises(StateError, match="already revoked"):
        delegation.revoke_delegation(db, ACTOR, "DEL-1")
    # Revoking frees the pair for a fresh delegation.
    make(db, "DEL-2", "boss", "pat")


def test_expiring_report(db: Database) -> None:
    make(db, "DEL-1", "boss", "pat", ends_on="2027-01-20")
    make(db, "DEL-2", "boss", "jo", scope="credit", ends_on="2027-03-01")
    rows = delegation.expiring_delegations(db, "2027-01-15", within_days=14)
    assert [(r["code"], r["days_left"]) for r in rows] == [("DEL-1", 5)]


def test_decide_on_behalf_of_delegator(db: Database) -> None:
    add_staff(db, ACTOR, "boss", "Boss", "supervisor")
    make(db, "DEL-1", "boss", "pat", scope="contract", starts_on="2026-01-01", ends_on="2027-12-31")
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1")
    # A contract-scoped delegation does not cover a general request.
    with pytest.raises(StateError, match="no delegation"):
        approval_decisions.decide(db, "pat", "APR-1", "approve", on_behalf_of="boss")
    delegation.revoke_delegation(db, ACTOR, "DEL-1")
    make(db, "DEL-2", "boss", "pat", scope="all", starts_on="2026-01-01", ends_on="2027-12-31")
    decided = approval_decisions.decide(db, "pat", "APR-1", "approve", on_behalf_of="boss")
    assert decided["status"] == "approved"
    assert decided["decisions"][0]["approver"] == "pat"
    assert decided["decisions"][0]["on_behalf_of"] == "boss"
