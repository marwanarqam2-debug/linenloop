"""Policy bands: overlap refusal, resolution, explanation, seeding."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import approval_policy as policy
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_create_and_resolve_bands(db: Database) -> None:
    policy.create_policy(db, ACTOR, "PUR-A", "purchase", 0, 99999)
    policy.create_policy(
        db,
        ACTOR,
        "PUR-B",
        "purchase",
        100000,
        None,
        required_approvals=2,
        required_role="supervisor",
        sla_hours=72,
    )
    assert policy.resolve_policy(db, "purchase", 0)["code"] == "PUR-A"  # type: ignore[index]
    assert policy.resolve_policy(db, "purchase", 99999)["code"] == "PUR-A"  # type: ignore[index]
    large = policy.resolve_policy(db, "purchase", 100000)
    assert large is not None
    assert large["code"] == "PUR-B"
    assert large["required_approvals"] == 2
    assert policy.resolve_policy(db, "credit", 100) is None


def test_overlapping_bands_refused(db: Database) -> None:
    policy.create_policy(db, ACTOR, "PUR-A", "purchase", 0, 99999)
    with pytest.raises(ConflictError, match="overlaps active policy PUR-A"):
        policy.create_policy(db, ACTOR, "PUR-B", "purchase", 50000, 150000)
    with pytest.raises(ConflictError, match="overlaps"):
        policy.create_policy(db, ACTOR, "PUR-C", "purchase", 99999, None)
    # Another kind may reuse the same amounts freely.
    policy.create_policy(db, ACTOR, "CRD-A", "credit", 0, 99999)
    # Retiring frees the band for a replacement.
    policy.retire_policy(db, ACTOR, "PUR-A")
    policy.create_policy(db, ACTOR, "PUR-B", "purchase", 0, 49999)
    assert policy.resolve_policy(db, "purchase", 75000) is None
    with pytest.raises(StateError, match="already retired"):
        policy.retire_policy(db, ACTOR, "PUR-A")


def test_create_validation(db: Database) -> None:
    with pytest.raises(ConflictError, match="maximum"):
        policy.create_policy(db, ACTOR, "P-1", "purchase", 100, 50)
    with pytest.raises(ValidationError, match="required approvals"):
        policy.create_policy(db, ACTOR, "P-1", "purchase", 0, None, required_approvals=0)
    with pytest.raises(ValidationError, match="required role"):
        policy.create_policy(db, ACTOR, "P-1", "purchase", 0, None, required_role="boss")
    with pytest.raises(ValidationError, match="approval kind"):
        policy.create_policy(db, ACTOR, "P-1", "invoice", 0, None)
    with pytest.raises(ValidationError, match="SLA hours"):
        policy.create_policy(db, ACTOR, "P-1", "purchase", 0, None, sla_hours=0)


def test_explain_matched_and_unmatched(db: Database) -> None:
    policy.seed_default_policies(db, ACTOR)
    matched = policy.explain_policy(db, "purchase", 250000)
    assert matched["matched"] is True
    assert matched["policy_code"] == "PUR-MID"
    assert matched["required_role"] == "supervisor"
    assert matched["sla_hours"] == 72
    assert "100000..999999" in matched["why"]
    covers = {row["code"]: row["covers"] for row in matched["considered"]}
    assert covers == {"PUR-SMALL": False, "PUR-MID": True, "PUR-LARGE": False}
    policy.retire_policy(db, ACTOR, "GEN-STD")
    unmatched = policy.explain_policy(db, "general", 100)
    assert unmatched["matched"] is False
    assert unmatched["required_approvals"] == policy.DEFAULT_REQUIRED_APPROVALS
    assert unmatched["sla_hours"] == policy.DEFAULT_SLA_HOURS


def test_seed_defaults_idempotent_and_bands_tile(db: Database) -> None:
    first = policy.seed_default_policies(db, ACTOR)
    assert len(first["created"]) == 8
    assert first["skipped"] == []
    second = policy.seed_default_policies(db, ACTOR)
    assert second["created"] == []
    assert len(second["skipped"]) == 8
    # Every amount for the seeded kinds resolves to exactly one band.
    for kind in ("purchase", "credit", "contract", "general"):
        for amount in (0, 1, 99999, 100000, 499999, 500000, 999999, 1000000, 10**9):
            assert policy.resolve_policy(db, kind, amount) is not None, (kind, amount)
    large = policy.resolve_policy(db, "purchase", 5000000)
    assert large is not None and large["required_approvals"] == 2
    listed = policy.list_policies(db, kind="purchase", status="active")
    assert [row["code"] for row in listed] == ["PUR-SMALL", "PUR-MID", "PUR-LARGE"]
