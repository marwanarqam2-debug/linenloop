"""Credit insurance behaviour: limits, cover, claims, recovery."""

from __future__ import annotations

import pytest

from capital_seed import SECOND, capital_world, paid_claim
from conftest import ACTOR
from linenloop import capital_claims, capital_policies
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_cover_check_exact_and_uncovered(db: Database) -> None:
    capital_world(db)
    # 400000 exposure, 10000 excess, 90% indemnity: covered 351000.
    result = capital_policies.cover_check(db, "HTL-01", 400_000, "2027-02-01")
    assert result["covered_cents"] == 351_000
    assert result["uncovered_cents"] == 49_000
    assert result["fully_covered"] is False
    assert result["limit_code"] == "LIM-1"
    # Above the insured limit the cap bites before the excess:
    # eligible = 1000000 - 10000, covered = 90% of that.
    capped = capital_policies.cover_check(db, "HTL-01", 2_000_000, "2027-02-01")
    assert capped["eligible_cents"] == 990_000
    assert capped["covered_cents"] == 891_000
    # No live limit: nothing covered, named as such.
    none = capital_policies.cover_check(db, "HTL-99", 100_000, "2027-02-01")
    assert none["covered_cents"] == 0 and none["policy_code"] == ""
    # Suspended cover is not cover.
    capital_policies.set_limit_status(db, ACTOR, "LIM-2", "suspended")
    suspended = capital_policies.cover_check(db, "HTL-02", 100_000, "2027-02-01")
    assert suspended["covered_cents"] == 0


def test_limit_uniqueness_and_policy_term(db: Database) -> None:
    capital_world(db)
    with pytest.raises(ConflictError):
        capital_policies.add_limit(
            db, ACTOR, "LIM-9", "POL-1", "HTL-01", 100_000, "2027-01-01", "2027-12-31"
        )
    with pytest.raises(ValidationError):
        capital_policies.add_limit(
            db, ACTOR, "LIM-9", "POL-1", "HTL-09", 100_000, "2027-01-01", "2028-06-30"
        )
    capital_policies.set_limit_status(db, ACTOR, "LIM-1", "withdrawn")
    capital_policies.add_limit(
        db, ACTOR, "LIM-9", "POL-1", "HTL-01", 100_000, "2027-06-01", "2027-12-31"
    )
    with pytest.raises(StateError):
        capital_policies.set_limit_status(db, ACTOR, "LIM-1", "active")


def test_policy_validation_and_transitions(db: Database) -> None:
    with pytest.raises(ValidationError):
        capital_policies.add_policy(
            db, ACTOR, "POL-X", "X", "Insurer", "2027-01-01", "2027-12-31", 0, 1_000_000
        )
    with pytest.raises(ValidationError):
        capital_policies.add_policy(
            db, ACTOR, "POL-X", "X", "Insurer", "2027-12-31", "2027-01-01", 9000, 1_000_000
        )
    capital_world(db)
    with pytest.raises(StateError):
        capital_policies.set_policy_status(db, ACTOR, "POL-1", "active")
    with pytest.raises(ValidationError):
        capital_policies.set_policy_status(db, ACTOR, "POL-1", "paused")
    with pytest.raises(ValidationError):
        capital_policies.cover_check(db, "HTL-01", True, "2027-02-01")  # type: ignore[arg-type]


def test_claim_lifecycle_second_person_and_recovery(db: Database) -> None:
    capital_world(db)
    claim = capital_claims.file_claim(
        db, ACTOR, "CLM-1", "HTL-01", "INV-900", 400_000, "2027-02-01"
    )
    assert claim["eligible_cents"] == 390_000
    assert claim["covered_cents"] == 351_000
    assert claim["status"] == "notified"
    with pytest.raises(StateError):
        capital_claims.decide_claim(db, SECOND, "CLM-1", "approved", "2027-02-02")
    capital_claims.assess_claim(db, ACTOR, "CLM-1", "2027-02-05")
    # The filer cannot approve their own claim.
    with pytest.raises(ConflictError):
        capital_claims.decide_claim(db, ACTOR, "CLM-1", "approved", "2027-02-06")
    capital_claims.decide_claim(db, SECOND, "CLM-1", "approved", "2027-02-06")
    with pytest.raises(ValidationError):
        capital_claims.pay_claim(db, ACTOR, "CLM-1", 351_001, "2027-02-10")
    capital_claims.pay_claim(db, ACTOR, "CLM-1", 351_000, "2027-02-10")
    recovered = capital_claims.record_recovery(db, ACTOR, "CLM-1", 100_000, "2027-03-01")
    assert recovered["insurer_recovery_cents"] == 90_000
    assert recovered["retained_recovery_cents"] == 10_000
    # Full recovery: insurer capped at paid, house keeps the excess.
    recovered = capital_claims.record_recovery(db, ACTOR, "CLM-1", 300_000, "2027-03-15")
    assert recovered["recovered_cents"] == 400_000
    assert recovered["insurer_recovery_cents"] == 351_000
    assert recovered["retained_recovery_cents"] == 49_000
    with pytest.raises(ValidationError):
        capital_claims.record_recovery(db, ACTOR, "CLM-1", 1, "2027-03-16")
    closed = capital_claims.close_claim(db, ACTOR, "CLM-1", "2027-03-20")
    assert closed["status"] == "closed"


def test_claim_needs_live_limit_and_aggregate_cap(db: Database) -> None:
    capital_world(db)
    with pytest.raises(StateError):
        capital_claims.file_claim(db, ACTOR, "CLM-X", "HTL-99", "INV-1", 100_000, "2027-02-01")
    # Shrink the aggregate via a second small policy is not possible;
    # instead approve claims until the 5000000 aggregate refuses.
    paid_claim(db)
    for index in range(2, 8):
        code = f"CLM-{index}"
        capital_claims.file_claim(
            db, ACTOR, code, "HTL-01", f"INV-90{index}", 1_000_000, "2027-02-01"
        )
        capital_claims.assess_claim(db, ACTOR, code, "2027-02-05")
        # Each covers 891000; 351000 + 5*891000 = 4806000 fits, sixth breaches.
        if index <= 6:
            capital_claims.decide_claim(db, SECOND, code, "approved", "2027-02-06")
        else:
            with pytest.raises(ConflictError):
                capital_claims.decide_claim(db, SECOND, code, "approved", "2027-02-06")


def test_blank_actor_refused(db: Database) -> None:
    capital_world(db)
    with pytest.raises(ValidationError):
        capital_claims.file_claim(db, "  ", "CLM-1", "HTL-01", "INV-1", 100_000, "2027-02-01")
