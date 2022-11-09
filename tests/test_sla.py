"""SLA ladder levels, idempotent escalation sweep, acknowledgement."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import approvals, sla, workflow_instances, workflow_seed
from linenloop.db import Database
from linenloop.errors import NotFoundError, StateError


def pending_request(db: Database, sla_hours: int = 48) -> None:
    # No policy seeded: default SLA is 48h; requested Monday 09:00.
    approvals.request_approval(
        db, ACTOR, "APR-1", "general", "GEN-1", requested_at="2027-01-04T09:00"
    )


def test_ladder_levels_by_elapsed_share(db: Database) -> None:
    pending_request(db)
    assert sla.sla_breaches(db, "2027-01-05T08:00") == []  # 23h: under 75%
    warn = sla.sla_breaches(db, "2027-01-05T21:00")  # 36h = 75%
    assert [(c["ref_code"], c["level"], c["hours_overdue"]) for c in warn] == [
        ("APR-1", "warn", -12.0)
    ]
    breach = sla.sla_breaches(db, "2027-01-06T09:00")  # 48h = 100%
    assert breach[0]["level"] == "breach"
    assert breach[0]["hours_overdue"] == 0.0
    escalated = sla.sla_breaches(db, "2027-01-08T09:00")  # 96h = 200%
    assert escalated[0]["level"] == "escalate"
    assert escalated[0]["hours_overdue"] == 48.0
    assert escalated[0]["due_at"] == "2027-01-06T09:00:00"


def test_decided_requests_leave_the_clock(db: Database) -> None:
    pending_request(db)
    approvals.decide(db, "pat", "APR-1", "approve")
    assert sla.sla_clocks(db, "2027-01-20T09:00") == []


def test_instance_clocks_use_due_time(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    workflow_instances.start_instance(
        db,
        ACTOR,
        "WI-1",
        "general",
        "GEN-1",
        started_at="2027-01-04T09:00",
        sla_hours=24,
    )
    breaches = sla.sla_breaches(db, "2027-01-05T09:00")
    assert [(c["ref_kind"], c["ref_code"], c["level"], c["waiting_on"]) for c in breaches] == [
        ("instance", "WI-1", "breach", "submitted")
    ]


def test_run_escalations_idempotent_per_level(db: Database) -> None:
    pending_request(db)
    first = sla.run_escalations(db, ACTOR, "2027-01-06T10:00")  # past breach
    assert [(e["level"], e["to"]) for e in first["created"]] == [
        ("warn", "supervisor"),
        ("breach", "supervisor"),
    ]
    again = sla.run_escalations(db, ACTOR, "2027-01-06T11:00")
    assert again["created"] == []
    later = sla.run_escalations(db, ACTOR, "2027-01-09T09:00")  # past 200%
    assert [(e["level"], e["to"]) for e in later["created"]] == [("escalate", "office")]
    events = sla.list_escalations(db, ref_kind="request")
    assert [e["level"] for e in events] == ["warn", "breach", "escalate"]


def test_escalation_routes_to_required_role(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)  # contract band wants supervisor
    approvals.request_approval(
        db, ACTOR, "APR-1", "general", "GEN-1", amount_cents=10, requested_at="2027-01-04T09:00"
    )
    # General policy has no role; supervisor is the fallback rung.
    created = sla.run_escalations(db, ACTOR, "2027-01-06T09:00")["created"]
    assert {e["to"] for e in created} == {"supervisor"}


def test_acknowledge_escalation(db: Database) -> None:
    pending_request(db)
    sla.run_escalations(db, ACTOR, "2027-01-06T09:00")
    events = sla.list_escalations(db, unacknowledged_only=True)
    assert len(events) == 2
    acked = sla.acknowledge_escalation(db, "pat", int(events[0]["id"]), at="2027-01-06T10:00")
    assert acked["acknowledged_by"] == "pat"
    assert acked["acknowledged_at"] == "2027-01-06T10:00:00"
    assert len(sla.list_escalations(db, unacknowledged_only=True)) == 1
    with pytest.raises(StateError, match="already acknowledged"):
        sla.acknowledge_escalation(db, "pat", int(events[0]["id"]))
    with pytest.raises(NotFoundError):
        sla.acknowledge_escalation(db, "pat", 9999)


def test_instance_escalation_and_breach_ordering(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    workflow_instances.start_instance(
        db,
        ACTOR,
        "WI-1",
        "general",
        "GEN-1",
        started_at="2027-01-01T09:00",
        sla_hours=24,
    )
    pending_request(db)
    breaches = sla.sla_breaches(db, "2027-01-06T09:00")
    # Instance is 96h overdue, request exactly at breach: instance first.
    assert [c["ref_code"] for c in breaches] == ["WI-1", "APR-1"]
    created = sla.run_escalations(db, ACTOR, "2027-01-06T09:00")["created"]
    instance_events = [e for e in created if e["ref_code"] == "WI-1"]
    assert [(e["level"], e["to"]) for e in instance_events] == [
        ("warn", "supervisor"),
        ("breach", "supervisor"),
        ("escalate", "office"),
    ]
    assert sla.list_escalations(db, ref_kind="instance")[0]["ref_code"] == "WI-1"
