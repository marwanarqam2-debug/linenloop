"""Franchisee registry, agreement lifecycle, grants and assignments."""

from __future__ import annotations

import pytest

from franchise_seed import (
    ACTOR,
    agreement,
    assignment,
    franchisee,
    grant,
    operating_franchise,
    plant,
    statement,
    territory,
)
from linenloop import franchise_agreements as agreements
from linenloop import franchise_grants as grants
from linenloop import franchise_lifecycle as lifecycle
from linenloop import franchisees
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_franchisee_lifecycle_and_exit_guards(db: Database) -> None:
    row = franchisee(db, activate=False)
    assert row["status"] == "prospect"
    with pytest.raises(StateError) as exc:
        franchisees.set_franchisee_status(db, ACTOR, "FR-1", "suspended")
    assert exc.value.code == "state"
    franchisees.set_franchisee_status(db, ACTOR, "FR-1", "active")
    agreement(db)
    with pytest.raises(ConflictError, match="live agreement"):
        franchisees.set_franchisee_status(db, ACTOR, "FR-1", "exited")
    with pytest.raises(ConflictError, match="already exists"):
        franchisee(db)
    with pytest.raises(NotFoundError) as exc:
        franchisees.get_franchisee(db, "FR-99")
    assert exc.value.code == "not_found"
    with pytest.raises(ValidationError):
        franchisees.add_franchisee(db, ACTOR, "FR-2", "x", "y", "trust")
    with pytest.raises(ValidationError):  # blank actor is refused by @mutation
        franchisees.add_franchisee(db, " ", "FR-2", "x", "y", "company")


def test_agreement_terms_are_explicit_and_validated(db: Database) -> None:
    franchisee(db, activate=False)
    with pytest.raises(ValidationError, match="at most 5000"):
        agreement(db, activate=False, royalty_bps=5001)
    with pytest.raises(ValidationError, match="integer basis points"):
        agreement(db, activate=False, royalty_bps=True)
    with pytest.raises(ValidationError, match="integer cents"):
        agreement(db, activate=False, minimum_royalty_cents=10.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="after its start"):
        agreement(db, activate=False, ends_on="2027-01-01")
    row = agreement(db, activate=False)
    assert row["status"] == "draft" and row["signed_on"] is None
    # A prospect franchisee cannot be silently promoted by activation.
    with pytest.raises(StateError, match="prospect"):
        agreements.activate_agreement(db, ACTOR, "AGR-1", "2026-12-15")
    franchisees.set_franchisee_status(db, ACTOR, "FR-1", "active")
    with pytest.raises(ValidationError, match="after the term start"):
        agreements.activate_agreement(db, ACTOR, "AGR-1", "2027-01-02")
    row = agreements.activate_agreement(db, ACTOR, "AGR-1", "2026-12-15")
    assert row["status"] == "active" and row["signed_on"] == "2026-12-15"


def test_suspend_expire_and_expiring_report(db: Database) -> None:
    franchisee(db)
    agreement(db)
    with pytest.raises(StateError, match="cannot expire"):
        agreements.set_agreement_status(db, ACTOR, "AGR-1", "expired", "2029-12-31")
    agreements.set_agreement_status(db, ACTOR, "AGR-1", "suspended", "2028-01-01")
    agreements.set_agreement_status(db, ACTOR, "AGR-1", "active", "2028-02-01")
    rows = lifecycle.expiring_agreements(db, "2029-10-01", 180)
    assert [(r["code"], r["days_left"], r["renewal_code"]) for r in rows] == [("AGR-1", 91, None)]
    row = agreements.set_agreement_status(db, ACTOR, "AGR-1", "expired", "2030-01-01")
    assert row["status"] == "expired"


def test_renewal_window_terms_and_supersession(db: Database) -> None:
    franchisee(db)
    agreement(db)  # ends 2029-12-31, notice 90 days -> window from 2029-10-02
    with pytest.raises(StateError, match="renewal window"):
        lifecycle.renew_agreement(db, ACTOR, "AGR-1", "AGR-2", "2029-10-01")
    renewal = lifecycle.renew_agreement(db, ACTOR, "AGR-1", "AGR-2", "2029-11-01", royalty_bps=650)
    assert renewal["status"] == "draft"
    assert renewal["starts_on"] == "2030-01-01"
    assert renewal["ends_on"] == "2032-12-31"  # 36 months from 2030-01-01
    assert renewal["royalty_bps"] == 650  # override
    assert renewal["marketing_bps"] == 200  # carried
    assert renewal["initial_fee_cents"] == 0
    assert renewal["predecessor_code"] == "AGR-1"
    agreements.activate_agreement(db, ACTOR, "AGR-2", "2029-12-01")
    assert agreements.get_agreement(db, "AGR-1")["status"] == "superseded"
    assert agreements.get_agreement(db, "AGR-2")["status"] == "active"


def test_renewal_blocked_by_arrears(db: Database) -> None:
    franchisee(db)
    agreement(db)
    statement(db)  # issued, due 2027-02-20, unpaid
    with pytest.raises(ConflictError, match="arrears"):
        lifecycle.renew_agreement(db, ACTOR, "AGR-1", "AGR-2", "2029-11-01")


def test_termination_kinds_and_cascade(db: Database) -> None:
    operating_franchise(db)
    # Without cause needs the contracted 90 days.
    with pytest.raises(StateError, match="90 days"):
        lifecycle.terminate_agreement(
            db, ACTOR, "AGR-1", "without_cause", "2028-01-01", "2028-02-01", "network exit"
        )
    # For cause needs cause on record.
    with pytest.raises(StateError, match="cause on record"):
        lifecycle.terminate_agreement(
            db, ACTOR, "AGR-1", "for_cause", "2028-01-01", "2028-01-15", "breach"
        )
    row = lifecycle.terminate_agreement(
        db, ACTOR, "AGR-1", "without_cause", "2028-01-01", "2028-04-01", "network exit"
    )
    assert row["status"] == "terminated" and row["terminated_on"] == "2028-04-01"
    # Grant and assignment ended on the effective date, not erased.
    assert grants.get_grant(db, "GR-1")["ended_on"] == "2028-04-01"
    assert grants.get_assignment(db, "AS-1")["status"] == "ended"
    audit = db.query_one(
        "SELECT detail FROM audit_log WHERE action = 'franchise_agreement.status' ORDER BY id DESC"
    )
    assert audit and '"grants_assignments_ended": 2' in str(audit["detail"])


def test_exclusive_grant_conflicts_and_shared_coexistence(db: Database) -> None:
    operating_franchise(db)
    franchisee(db, "FR-2")
    agreement(db, "AGR-2", "FR-2")
    with pytest.raises(ConflictError, match="conflicts with GR-1"):
        grant(db, "GR-2", "AGR-2", "TER-1", "shared")
    conflicts = grants.grant_conflicts(db, "TER-1", "AGR-2", "shared", "2027-01-01", "2029-12-31")
    assert [c["code"] for c in conflicts] == ["GR-1"]
    # Ending the exclusive grant frees the future, not the past.
    grants.end_grant(db, ACTOR, "GR-1", "2028-06-30", "territory redraw")
    with pytest.raises(ConflictError):
        grant(db, "GR-2", "AGR-2", "TER-1", "exclusive", "2028-01-01", "2029-12-31")
    row = grant(db, "GR-2", "AGR-2", "TER-1", "exclusive", "2028-07-01", "2029-12-31")
    assert row["status"] == "active"
    # Shared grants to different agreements coexist on a fresh territory.
    territory(db, "TER-2")
    grant(db, "GR-3", "AGR-1", "TER-2", "shared")
    grant(db, "GR-4", "AGR-2", "TER-2", "shared")
    # But one agreement cannot hold the same territory twice at once.
    with pytest.raises(ConflictError):
        grant(db, "GR-5", "AGR-1", "TER-2", "shared")
    with pytest.raises(ValidationError, match="outside the agreement term"):
        grant(db, "GR-6", "AGR-1", "TER-2", "shared", "2026-01-01", "2029-12-31")


def test_plant_assignment_single_operator(db: Database) -> None:
    operating_franchise(db)
    franchisee(db, "FR-2")
    agreement(db, "AGR-2", "FR-2")
    with pytest.raises(ConflictError, match="already operated"):
        assignment(db, "AS-2", "AGR-2", "PL-1")
    assert grants.operator_on(db, "PL-1", "2028-01-01")["agreement_code"] == "AGR-1"  # type: ignore[index]
    grants.end_assignment(db, ACTOR, "AS-1", "2028-06-30", "handover")
    assert grants.operator_on(db, "PL-1", "2028-07-01") is None
    assignment(db, "AS-2", "AGR-2", "PL-1", "2028-07-01", "2029-12-31")
    assert grants.operator_on(db, "PL-1", "2028-07-01")["agreement_code"] == "AGR-2"  # type: ignore[index]
    plant(db, "PL-2")
    with pytest.raises(StateError, match="only active ones end"):
        grants.end_assignment(db, ACTOR, "AS-1", "2028-07-01", "again")
