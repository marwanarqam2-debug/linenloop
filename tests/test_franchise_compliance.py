"""Audits and cure periods, transfer workflow, opening pipeline."""

from __future__ import annotations

import pytest

from franchise_seed import (
    ACTOR,
    agreement,
    assignment,
    franchisee,
    operating_franchise,
    plant,
    statement,
    territory,
)
from linenloop import franchise_agreements as agreements
from linenloop import franchise_audits as audits
from linenloop import franchise_lifecycle as lifecycle
from linenloop import franchise_network as network
from linenloop import franchise_opening as opening
from linenloop import franchise_transfers as transfers
from linenloop import franchisees
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _audit(db: Database, score: int = 7500, outcome: str = "conditional") -> None:
    audits.add_audit(db, ACTOR, "AUD-1", "AGR-1", "compliance", "2027-03-01", "inspector")
    audits.set_audit_status(db, ACTOR, "AUD-1", "in_progress", "2027-03-01")
    audits.set_audit_status(db, ACTOR, "AUD-1", "completed", "2027-03-05", score, outcome)


def test_audit_score_outcome_bands(db: Database) -> None:
    franchisee(db)
    agreement(db)
    audits.add_audit(db, ACTOR, "AUD-1", "AGR-1", "brand", "2027-03-01", "inspector")
    with pytest.raises(ValidationError, match="explicit score"):
        audits.set_audit_status(db, ACTOR, "AUD-1", "completed", "2027-03-05")
    with pytest.raises(ValidationError, match="is a fail, not a pass"):
        audits.set_audit_status(db, ACTOR, "AUD-1", "completed", "2027-03-05", 5000, "pass")
    row = audits.set_audit_status(db, ACTOR, "AUD-1", "completed", "2027-03-05", 8000, "pass")
    assert row["outcome"] == "pass" and row["score_bps"] == 8000
    with pytest.raises(StateError, match="cannot move"):
        audits.set_audit_status(db, ACTOR, "AUD-1", "cancelled", "2027-03-06", reason="x")


def test_finding_cure_period_overdue_and_waive_rules(db: Database) -> None:
    franchisee(db)
    agreement(db)
    _audit(db)
    row = audits.add_finding(
        db, ACTOR, "F-1", "AUD-1", "critical", "no hot water", "2027-03-05", 14
    )
    assert row["due_on"] == "2027-03-19"
    audits.add_finding(db, ACTOR, "F-2", "AUD-1", "minor", "signage", "2027-03-05", 30)
    assert audits.overdue_findings(db, "2027-03-19") == []
    overdue = audits.overdue_findings(db, "2027-03-25")
    assert [(r["code"], r["days_overdue"], r["escalated"]) for r in overdue] == [("F-1", 6, True)]
    with pytest.raises(StateError, match="cannot be waived"):
        audits.waive_finding(db, ACTOR, "F-1", "let it go")
    with pytest.raises(ValidationError, match="evidence"):
        audits.cure_finding(db, ACTOR, "F-1", "2027-03-25", "")
    cured = audits.cure_finding(db, ACTOR, "F-1", "2027-03-25", "PHOTO-9")
    assert cured["status"] == "cured" and cured["late"] is True
    waived = audits.waive_finding(db, ACTOR, "F-2", "rebrand scheduled")
    assert waived["status"] == "waived"
    summary = network.compliance_summary(db, "2027-03-25")
    assert summary["overdue_count"] == 0
    assert summary["audit_outcomes"] == {"conditional": 1}


def test_overdue_finding_is_for_cause_ground(db: Database) -> None:
    franchisee(db)
    agreement(db)
    _audit(db)
    audits.add_finding(db, ACTOR, "F-1", "AUD-1", "major", "training records", "2027-03-05", 10)
    row = lifecycle.terminate_agreement(
        db, ACTOR, "AGR-1", "for_cause", "2027-03-20", "2027-03-31", "uncured major"
    )
    assert row["status"] == "terminated" and row["termination_kind"] == "for_cause"


def test_transfer_workflow_and_fee(db: Database) -> None:
    operating_franchise(db)
    franchisee(db, "FR-2", activate=False)
    row = transfers.add_transfer(
        db, ACTOR, "TR-1", "AGR-1", "FR-2", "2028-01-01", "2028-03-01", 5000000
    )
    assert row["fee_cents"] == 100000  # 2% of $50,000 price
    assert row["status"] == "draft"
    with pytest.raises(StateError, match="only submitted"):
        transfers.decide_transfer(db, ACTOR, "TR-1", "approved", "2028-01-10")
    transfers.set_transfer_status(db, ACTOR, "TR-1", "submitted")
    # Incoming franchisee must be active before approval.
    with pytest.raises(StateError, match="prospect"):
        transfers.decide_transfer(db, ACTOR, "TR-1", "approved", "2028-01-10")
    franchisees.set_franchisee_status(db, ACTOR, "FR-2", "active")
    transfers.decide_transfer(db, ACTOR, "TR-1", "approved", "2028-01-10")
    with pytest.raises(ValidationError, match="precedes the effective date"):
        transfers.complete_transfer(db, ACTOR, "TR-1", "2028-02-01")
    row = transfers.complete_transfer(db, ACTOR, "TR-1", "2028-03-01")
    assert row["status"] == "completed"
    moved = agreements.get_agreement(db, "AGR-1")
    assert moved["franchisee_code"] == "FR-2" and moved["status"] == "active"
    # Grants stay with the agreement.
    from linenloop import franchise_grants as grants

    assert grants.get_grant(db, "GR-1")["franchisee_code"] == "FR-2"


def test_transfer_blocked_by_arrears_and_criticals(db: Database) -> None:
    franchisee(db)
    agreement(db)
    franchisee(db, "FR-2")
    statement(db)  # due 2027-02-20, unpaid
    transfers.add_transfer(db, ACTOR, "TR-1", "AGR-1", "FR-2", "2027-02-01", "2027-03-01", 1000000)
    transfers.set_transfer_status(db, ACTOR, "TR-1", "submitted")
    with pytest.raises(ConflictError, match="arrears"):
        transfers.decide_transfer(db, ACTOR, "TR-1", "approved", "2027-02-10")
    with pytest.raises(ValidationError, match="rejection reason"):
        transfers.decide_transfer(db, ACTOR, "TR-1", "rejected", "2027-02-10")
    row = transfers.decide_transfer(
        db, ACTOR, "TR-1", "rejected", "2027-02-10", "arrears outstanding"
    )
    assert row["status"] == "rejected" and row["decided_by"] == ACTOR


def test_opening_pipeline_gates_and_launch(db: Database) -> None:
    franchisee(db)
    agreement(db)
    territory(db)
    plant(db)
    assignment(db)
    row = opening.add_opening(
        db, ACTOR, "OP-1", "FR-1", "Riverside", "2027-06-01", "AGR-1", "TER-1", "PL-1"
    )
    assert row["status"] == "prospect" and row["items_total"] == 10
    due = {i["item_key"]: i["due_on"] for i in row["items"]}
    assert due["site_lease"] == "2027-03-03"  # 90 days before target
    assert due["brand_inspection"] == "2027-05-31"
    with pytest.raises(StateError, match="next stage is site_review"):
        opening.advance_opening(db, ACTOR, "OP-1", "buildout", "2027-02-01")
    opening.advance_opening(db, ACTOR, "OP-1", "site_review", "2027-02-01")
    with pytest.raises(ConflictError, match="site_lease"):
        opening.advance_opening(db, ACTOR, "OP-1", "site_approved", "2027-02-15")
    with pytest.raises(StateError, match="cannot be waived"):
        opening.set_opening_item(
            db, ACTOR, "OP-1", "permits", "waived", "2027-02-15", reason="pending"
        )
    for item in ("site_lease", "permits"):
        opening.set_opening_item(
            db, ACTOR, "OP-1", item, "done", "2027-02-20", evidence_ref=f"DOC-{item}"
        )
    opening.advance_opening(db, ACTOR, "OP-1", "site_approved", "2027-02-21")
    opening.advance_opening(db, ACTOR, "OP-1", "buildout", "2027-03-01")
    for item in ("buildout_complete", "equipment_installed"):
        opening.set_opening_item(
            db, ACTOR, "OP-1", item, "done", "2027-04-01", evidence_ref=f"DOC-{item}"
        )
    opening.advance_opening(db, ACTOR, "OP-1", "training", "2027-04-02")
    for item in ("staff_hired", "training_complete"):
        opening.set_opening_item(
            db, ACTOR, "OP-1", item, "done", "2027-05-01", evidence_ref=f"DOC-{item}"
        )
    opening.advance_opening(db, ACTOR, "OP-1", "ready", "2027-05-02")
    with pytest.raises(ConflictError, match="insurance_bound"):
        opening.advance_opening(db, ACTOR, "OP-1", "launched", "2027-06-01")
    opening.set_opening_item(
        db, ACTOR, "OP-1", "it_systems", "waived", "2027-05-20", reason="legacy POS retained"
    )
    for item in ("insurance_bound", "opening_stock", "brand_inspection"):
        opening.set_opening_item(
            db, ACTOR, "OP-1", item, "done", "2027-05-25", evidence_ref=f"DOC-{item}"
        )
    row = opening.advance_opening(db, ACTOR, "OP-1", "launched", "2027-06-01")
    assert row["status"] == "launched" and row["launched_on"] == "2027-06-01"
    assert row["items_done"] == 10


def test_opening_launch_needs_agreement_and_assignment(db: Database) -> None:
    franchisee(db)
    row = opening.add_opening(db, ACTOR, "OP-1", "FR-1", "Nowhere", "2027-06-01")
    for item in opening.CHECKLIST:
        opening.set_opening_item(
            db, ACTOR, "OP-1", item[0], "done", "2027-05-01", evidence_ref="DOC"
        )
    for stage in ("site_review", "site_approved", "buildout", "training", "ready"):
        opening.advance_opening(db, ACTOR, "OP-1", stage, "2027-05-02")
    with pytest.raises(ConflictError, match="no agreement"):
        opening.advance_opening(db, ACTOR, "OP-1", "launched", "2027-06-01")
    abandoned = opening.advance_opening(
        db, ACTOR, "OP-1", "abandoned", "2027-05-10", reason="site lost"
    )
    assert abandoned["status"] == "abandoned"
    assert row["items_total"] == 10
