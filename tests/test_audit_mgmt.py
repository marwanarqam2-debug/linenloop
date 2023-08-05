"""Audit management: engagements, findings, verification, ageing."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import audit_findings as af
from linenloop import audit_mgmt as am
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def plan(db: Database, code: str = "AUD-1", **kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "kind": "internal",
        "title": "Chemical store audit",
        "planned_start_on": "2027-02-01",
        "planned_end_on": "2027-02-10",
    }
    args.update(kw)
    return am.plan_audit(db, ACTOR, code, **args)  # type: ignore[arg-type]


def started(db: Database) -> None:
    make_plant(db)
    plan(db, plant_code="NORTH")
    am.start_audit(db, ACTOR, "AUD-1", "2027-02-01")


def test_plan_audit_rules(db: Database) -> None:
    with pytest.raises(ConflictError, match="external audit must name the auditor"):
        plan(db, kind="external")
    with pytest.raises(ConflictError, match="planned end date cannot precede"):
        plan(db, planned_end_on="2027-01-01")
    audit = plan(db, kind="external", auditor="Independent Assurance LLP")
    assert audit["status"] == "planned"
    assert audit["findings"] == 0


def test_finding_needs_fieldwork(db: Database) -> None:
    plan(db)
    with pytest.raises(StateError, match="findings need fieldwork"):
        af.add_finding(db, ACTOR, "AF-1", "AUD-1", "major", "Bund too small", "2027-03-01")


def test_finding_lifecycle_and_verification(db: Database) -> None:
    started(db)
    finding = af.add_finding(
        db,
        ACTOR,
        "AF-1",
        "AUD-1",
        "major",
        "Bund too small",
        "2027-03-01",
        category="environmental",
        recommendation="Enlarge bund to 110 percent",
    )
    assert finding["audit_kind"] == "internal"
    af.respond_to_finding(db, "owner", "AF-1", "Bund ordered", "2027-02-15")
    af.set_finding_status(db, "owner", "AF-1", "in_progress")
    af.set_finding_status(db, "owner", "AF-1", "ready_for_verification")
    with pytest.raises(ConflictError, match="second person"):
        af.verify_finding(db, "owner", "AF-1", "2027-02-28")
    bounced = af.verify_finding(
        db, ACTOR, "AF-1", "2027-02-28", notes="Bund not yet installed", passed=False
    )
    assert bounced["status"] == "in_progress"
    af.set_finding_status(db, "owner", "AF-1", "ready_for_verification")
    closed = af.verify_finding(db, ACTOR, "AF-1", "2027-03-05", notes="Seen installed")
    assert closed["status"] == "verified_closed"
    assert closed["verified_by"] == ACTOR
    assert am.get_audit(db, "AUD-1")["open_findings"] == 0


def test_accepted_risk_is_terminal_and_countable(db: Database) -> None:
    started(db)
    af.add_finding(db, ACTOR, "AF-1", "AUD-1", "minor", "Signage faded", "2027-03-01")
    accepted = af.set_finding_status(db, ACTOR, "AF-1", "accepted_risk")
    assert accepted["status"] == "accepted_risk"
    assert af.overdue_findings(db, "2027-06-01") == []
    summary = af.findings_summary(db)
    assert summary == [
        {"severity": "minor", "status": "accepted_risk", "findings": 1, "repeats": 0}
    ]


def test_complete_audit_blocked_by_open_critical(db: Database) -> None:
    started(db)
    af.add_finding(db, ACTOR, "AF-1", "AUD-1", "critical", "No segregation", "2027-03-01")
    am.set_audit_status(db, ACTOR, "AUD-1", "reporting")
    with pytest.raises(ConflictError, match="1 open critical finding"):
        am.complete_audit(db, ACTOR, "AUD-1", "2027-02-10", "REP-1", "unsatisfactory")
    af.set_finding_status(db, ACTOR, "AF-1", "accepted_risk")
    done = am.complete_audit(db, ACTOR, "AUD-1", "2027-02-10", "REP-1", "needs_improvement")
    assert done["status"] == "completed"
    assert done["overall_opinion"] == "needs_improvement"
    assert done["report_reference"] == "REP-1"


def test_repeat_finding_link(db: Database) -> None:
    started(db)
    af.add_finding(db, ACTOR, "AF-1", "AUD-1", "major", "Bund too small", "2027-03-01")
    plan(db, "AUD-2", planned_start_on="2027-08-01", planned_end_on="2027-08-05")
    am.start_audit(db, ACTOR, "AUD-2", "2027-08-01")
    repeat = af.add_finding(
        db, ACTOR, "AF-2", "AUD-2", "major", "Bund still small", "2027-09-01", repeat_of_code="AF-1"
    )
    assert repeat["repeat_of_code"] == "AF-1"
    ageing = {row["bucket"]: row for row in af.findings_ageing(db, "2027-08-10")}
    assert ageing["over_90_days"]["repeats"] == 0
    assert ageing["not_due"]["repeats"] == 1


def test_overdue_findings_ageing(db: Database) -> None:
    started(db)
    af.add_finding(db, ACTOR, "AF-OLD", "AUD-1", "critical", "Old", "2027-02-10")
    af.add_finding(db, ACTOR, "AF-MID", "AUD-1", "major", "Mid", "2027-04-20")
    af.add_finding(db, ACTOR, "AF-NEW", "AUD-1", "minor", "New", "2027-06-01")
    rows = af.overdue_findings(db, "2027-05-01")
    assert [(r["code"], r["days_overdue"], r["escalation_level"]) for r in rows] == [
        ("AF-OLD", 80, 2),
        ("AF-MID", 11, 1),
    ]
    ageing = {row["bucket"]: row for row in af.findings_ageing(db, "2027-05-01")}
    assert ageing["31_90_days"]["critical"] == 1
    assert ageing["8_30_days"]["major"] == 1
    assert ageing["not_due"]["findings"] == 1


def test_audit_programme_completion(db: Database) -> None:
    started(db)
    am.set_audit_status(db, ACTOR, "AUD-1", "reporting")
    am.complete_audit(db, ACTOR, "AUD-1", "2027-02-10", "REP-1", "satisfactory")
    plan(db, "AUD-2", planned_start_on="2027-03-01", planned_end_on="2027-03-05")
    plan(db, "AUD-3", planned_start_on="2027-04-01", planned_end_on="2027-04-05")
    am.set_audit_status(db, ACTOR, "AUD-3", "cancelled")
    programme = am.audit_programme(db, "2027-01-01", "2027-12-31")
    assert programme["planned"] == 2
    assert programme["completed"] == 1
    assert programme["completion_percent"] == 50.0
