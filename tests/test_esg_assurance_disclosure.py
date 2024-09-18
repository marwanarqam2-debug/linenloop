"""Assurance findings, disclosure sign-off, and finalisation gates."""

from __future__ import annotations

import pytest

from esg_seed import ACTOR, REVIEWER, january_plant, january_report
from linenloop import esg_assurance, esg_disclosure, esg_evidence, esg_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def _finding(db: Database, code: str = "F-1", severity: str = "major") -> None:
    esg_assurance.add_finding(
        db,
        "assurer",
        code,
        "RPT-2027-01",
        severity,
        "factor_provenance",
        "Gas factor source is operator-entered",
        "Trace the gas factor to its published source before finalising",
        "2027-02-05",
        "2027-02-20",
    )


def _checklist(db: Database) -> None:
    esg_disclosure.add_disclosure_item(
        db, ACTOR, "DISC-1", "ESG-2027", "GRI 305-1", "Direct (scope 1) GHG emissions"
    )
    esg_disclosure.add_disclosure_item(
        db, ACTOR, "DISC-2", "ESG-2027", "GRI 305-2", "Energy indirect (scope 2) GHG emissions"
    )


def test_finding_lifecycle_and_overdue(db: Database) -> None:
    january_plant(db)
    january_report(db)
    _finding(db)
    finding = esg_assurance.get_finding(db, "F-1")
    assert finding["status"] == "open" and finding["responses"] == 0
    with pytest.raises(ConflictError, match="no management response"):
        esg_assurance.close_finding(db, ACTOR, "F-1", "closed", "2027-02-15", "done")
    overdue = esg_assurance.overdue_findings(db, "2027-03-01")
    assert [row["code"] for row in overdue["overdue"]] == ["F-1"]
    assert overdue["overdue"][0]["days_overdue"] == 9
    assert overdue["major_overdue"] == 1
    responded = esg_assurance.respond_to_finding(
        db,
        ACTOR,
        "F-1",
        "Factor traced to supplier datasheet",
        "Attach datasheet to pack",
        "2027-02-18",
    )
    assert responded["status"] == "responded"
    assert responded["response_list"][0]["responder"] == ACTOR
    closed = esg_assurance.close_finding(
        db, REVIEWER, "F-1", "closed", "2027-02-19", "Evidence accepted"
    )
    assert closed["status"] == "closed" and closed["closed_by"] == REVIEWER
    with pytest.raises(StateError, match="already closed"):
        esg_assurance.close_finding(db, REVIEWER, "F-1", "accepted", "2027-02-19", "x")
    assert esg_assurance.overdue_findings(db, "2027-03-01")["overdue"] == []


def test_finding_acceptance_and_validation(db: Database) -> None:
    january_plant(db)
    january_report(db)
    _finding(db, code="F-2", severity="observation")
    accepted = esg_assurance.close_finding(
        db, ACTOR, "F-2", "accepted", "2027-02-15", "Risk carried; reviewed annually"
    )
    assert accepted["status"] == "accepted"
    with pytest.raises(ConflictError, match="due date"):
        esg_assurance.add_finding(
            db,
            "assurer",
            "F-3",
            "RPT-2027-01",
            "minor",
            "evidence",
            "t",
            "d",
            "2027-02-20",
            "2027-02-05",
        )


def test_disclosure_assessment_and_segregated_signoff(db: Database) -> None:
    january_plant(db)
    january_report(db)
    _checklist(db)
    checklist = esg_disclosure.checklist(db, "RPT-2027-01")
    assert checklist["items_total"] == 2 and checklist["complete"] is False
    with pytest.raises(ConflictError, match="evidence note"):
        esg_disclosure.assess_disclosure(
            db, ACTOR, "RPT-2027-01", "DISC-1", "complete", "", "2027-02-10"
        )
    esg_disclosure.assess_disclosure(
        db, ACTOR, "RPT-2027-01", "DISC-1", "complete", "Report line scope 1", "2027-02-10"
    )
    with pytest.raises(ConflictError, match="other than the assessor"):
        esg_disclosure.signoff_disclosure(db, ACTOR, "RPT-2027-01", "DISC-1", "2027-02-11")
    checklist = esg_disclosure.signoff_disclosure(
        db, REVIEWER, "RPT-2027-01", "DISC-1", "2027-02-11"
    )
    assert checklist["items_signed"] == 1
    with pytest.raises(StateError, match="signed off"):
        esg_disclosure.assess_disclosure(
            db, ACTOR, "RPT-2027-01", "DISC-1", "in_progress", "", "2027-02-12"
        )
    # Rejection returns the item to in-progress with the reason kept.
    checklist = esg_disclosure.reject_disclosure(
        db, REVIEWER, "RPT-2027-01", "DISC-1", "Cite the factor source"
    )
    item = next(i for i in checklist["items"] if i["item_code"] == "DISC-1")
    assert item["status"] == "in_progress" and item["signoff_status"] == "rejected"
    assert item["rejection_reason"] == "Cite the factor source"


def test_not_applicable_needs_rationale(db: Database) -> None:
    january_plant(db)
    january_report(db)
    _checklist(db)
    with pytest.raises(ConflictError, match="rationale"):
        esg_disclosure.assess_disclosure(
            db, ACTOR, "RPT-2027-01", "DISC-2", "not_applicable", "", "2027-02-10"
        )
    checklist = esg_disclosure.assess_disclosure(
        db,
        ACTOR,
        "RPT-2027-01",
        "DISC-2",
        "not_applicable",
        "No purchased steam; electricity only",
        "2027-02-10",
    )
    assert checklist["items"][1]["status"] == "not_applicable"


def test_finalisation_gates_then_success(db: Database) -> None:
    january_plant(db)
    january_report(db)
    with pytest.raises(ConflictError, match="no sealed evidence pack"):
        esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-15")
    esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    esg_evidence.seal_pack(db, ACTOR, "PACK-1", "2027-02-12")
    with pytest.raises(ConflictError, match="no disclosure checklist"):
        esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-15")
    _checklist(db)
    with pytest.raises(ConflictError, match="not signed off"):
        esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-15")
    for item in ("DISC-1", "DISC-2"):
        esg_disclosure.assess_disclosure(
            db, ACTOR, "RPT-2027-01", item, "complete", "In report", "2027-02-13"
        )
        esg_disclosure.signoff_disclosure(db, REVIEWER, "RPT-2027-01", item, "2027-02-14")
    _finding(db)
    with pytest.raises(ConflictError, match="open major"):
        esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-15")
    esg_assurance.respond_to_finding(db, ACTOR, "F-1", "Traced", "Attach", "2027-02-16")
    esg_assurance.close_finding(db, REVIEWER, "F-1", "closed", "2027-02-16", "Accepted")
    final = esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-17")
    assert final["status"] == "final" and final["finalised_by"] == ACTOR
    with pytest.raises(StateError, match="only a draft"):
        esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-18")


def test_assurance_summary_counts(db: Database) -> None:
    from linenloop import esg_overview

    january_plant(db)
    january_report(db)
    _finding(db)
    _finding(db, code="F-2", severity="minor")
    _checklist(db)
    esg_disclosure.assess_disclosure(
        db, ACTOR, "RPT-2027-01", "DISC-1", "complete", "In report", "2027-02-10"
    )
    esg_disclosure.signoff_disclosure(db, REVIEWER, "RPT-2027-01", "DISC-1", "2027-02-11")
    summary = esg_overview.assurance_summary(db)
    assert summary["open_major"] == 1
    assert summary["disclosure_by_signoff"] == {"signed": 1}
    assert {row["severity"] for row in summary["findings"]} == {"major", "minor"}


def test_disclosure_item_retire_and_wrong_definition(db: Database) -> None:
    january_plant(db)
    january_report(db)
    _checklist(db)
    esg_disclosure.retire_disclosure_item(db, ACTOR, "DISC-2")
    checklist = esg_disclosure.checklist(db, "RPT-2027-01")
    assert checklist["items_total"] == 1
    from esg_seed import definition

    definition(db, code="ESG-OTHER")
    esg_disclosure.add_disclosure_item(db, ACTOR, "DISC-X", "ESG-OTHER", "REF", "Other requirement")
    with pytest.raises(ConflictError, match="belongs to"):
        esg_disclosure.assess_disclosure(
            db, ACTOR, "RPT-2027-01", "DISC-X", "complete", "note", "2027-02-10"
        )
