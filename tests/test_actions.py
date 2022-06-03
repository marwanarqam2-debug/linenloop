"""Corrective actions: ownership, verification segregation, overdue."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import actions, incidents, staff
from linenloop.db import Database
from linenloop.errors import ConflictError


@pytest.fixture()
def seeded(db: Database) -> None:
    staff.add_staff(db, ACTOR, "SUP-1", "Sue", "supervisor")
    incidents.report_incident(
        db, ACTOR, "INC-1", "near_miss", "major", "2027-01-05T07:30", "Forklift in walkway"
    )
    incidents.investigate_incident(
        db, ACTOR, "INC-1", "Markings faded", root_cause="No repaint schedule"
    )


def test_action_lifecycle_and_incident_close_gate(db: Database, seeded: None) -> None:
    actions.add_action(
        db, ACTOR, "CA-1", "INC-1", "Repaint walkway", "2027-01-20", owner_code="SUP-1"
    )
    with pytest.raises(ConflictError, match="open corrective"):
        incidents.close_incident(db, ACTOR, "INC-1")
    actions.start_action(db, ACTOR, "CA-1")
    actions.complete_action(db, "sue", "CA-1", "Photos of new markings")
    with pytest.raises(ConflictError, match="second person"):
        actions.verify_action(db, "sue", "CA-1")
    verified = actions.verify_action(db, "pat", "CA-1")
    assert verified["verified_by"] == "pat"
    assert incidents.close_incident(db, ACTOR, "INC-1")["status"] == "closed"


def test_overdue_escalation_and_ageing(db: Database, seeded: None) -> None:
    actions.add_action(db, ACTOR, "CA-1", "INC-1", "Repaint", "2027-01-10")
    actions.add_action(db, ACTOR, "CA-2", "INC-1", "Brief drivers", "2027-02-01")
    overdue = actions.overdue_actions(db, "2027-02-15")
    assert [(r["code"], r["days_overdue"], r["escalation_level"]) for r in overdue] == [
        ("CA-1", 36, 3),
        ("CA-2", 14, 2),
    ]
    ageing = {r["bucket"]: r["actions"] for r in actions.action_ageing(db, "2027-02-15")}
    assert ageing == {"not_due": 0, "1_7_days": 0, "8_30_days": 1, "over_30_days": 1}
    actions.cancel_action(db, ACTOR, "CA-1", "Superseded by CA-2")
    assert [r["code"] for r in actions.list_actions(db, status="cancelled")] == ["CA-1"]
    with pytest.raises(ConflictError, match="before the incident"):
        actions.add_action(db, ACTOR, "CA-3", "INC-1", "Time travel", "2027-01-01")
