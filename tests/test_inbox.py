"""Inbox eligibility, ageing, latency, rates and bottlenecks."""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    approval_decisions,
    approvals,
    delegation,
    inbox,
    sod,
    workflow_instances,
    workflow_seed,
)
from linenloop.db import Database
from linenloop.staff import add_staff

AS_OF = "2027-01-10T09:00"


def request(
    db: Database, code: str, entity: str, by: str, at: str, kind: str = "general", amount: int = 100
) -> None:
    approvals.request_approval(db, by, code, kind, entity, amount_cents=amount, requested_at=at)


def test_inbox_excludes_own_and_decided(db: Database) -> None:
    request(db, "APR-1", "GEN-1", ACTOR, "2027-01-09T09:00")
    request(db, "APR-2", "GEN-2", "pat", "2027-01-09T10:00")
    request(db, "APR-3", "GEN-3", "pat", "2027-01-08T09:00")
    approval_decisions.decide(db, ACTOR, "APR-3", "approve", decided_at="2027-01-09T09:00")
    box = inbox.inbox_for(db, ACTOR, AS_OF)
    assert box["pending"] == 1
    assert box["items"][0]["code"] == "APR-2"
    assert box["items"][0]["age_hours"] == 23.0
    assert box["items"][0]["age_bucket"] == "0-1d"
    assert box["items"][0]["via"] == "self"
    # Non-strict mode lets the requester see their own request again.
    sod.set_strict_actor_mode(db, ACTOR, False)
    assert inbox.inbox_for(db, ACTOR, AS_OF)["pending"] == 2


def test_inbox_role_and_delegation_eligibility(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    add_staff(db, ACTOR, "boss", "Boss", "supervisor")
    add_staff(db, ACTOR, "pat", "Pat", "office")
    # Purchase mid band requires a supervisor.
    approvals.request_approval(
        db, ACTOR, "APR-1", "general", "GEN-1", amount_cents=100, requested_at="2027-01-09T09:00"
    )
    # Raw update: no domain call sets a role without a policy band, and
    # this test is about inbox eligibility, not policy resolution.
    with db.write():
        db.execute("UPDATE approval_requests SET required_role = 'supervisor' WHERE code = 'APR-1'")
    assert inbox.inbox_for(db, "pat", AS_OF)["pending"] == 0
    assert inbox.inbox_for(db, "boss", AS_OF)["pending"] == 1
    delegation.create_delegation(
        db, ACTOR, "DEL-1", "boss", "pat", "2027-01-01", "2027-01-31", scope="general"
    )
    box = inbox.inbox_for(db, "pat", AS_OF)
    assert box["pending"] == 1
    assert box["items"][0]["via"] == "delegation:boss"


def test_ageing_buckets(db: Database) -> None:
    request(db, "APR-1", "GEN-1", "pat", "2027-01-10T08:00")  # 1h
    request(db, "APR-2", "GEN-2", "pat", "2027-01-08T09:00")  # 2d
    request(db, "APR-3", "GEN-3", "pat", "2027-01-05T09:00")  # 5d
    request(db, "APR-4", "GEN-4", "pat", "2026-12-20T09:00")  # 21d
    report = inbox.ageing_report(db, AS_OF)
    assert report["pending"] == 4
    assert report["ageing"] == {"0-1d": 1, "1-3d": 1, "3-7d": 1, "7d+": 1}
    assert report["by_kind"]["general"]["7d+"] == 1
    box = inbox.inbox_for(db, ACTOR, AS_OF)
    assert [item["code"] for item in box["items"]] == ["APR-4", "APR-3", "APR-2", "APR-1"]


def test_workload_latency_and_rates(db: Database) -> None:
    for index, hours in enumerate((10, 20, 30, 100), start=1):
        request(db, f"APR-{index}", f"GEN-{index}", "pat", "2027-01-01T00:00")
        decided = f"2027-01-{(1 + hours // 24):02d}T{hours % 24:02d}:00"
        decision = "reject" if index == 4 else "approve"
        approval_decisions.decide(db, "jo", f"APR-{index}", decision, decided_at=decided)
    request(db, "APR-5", "GEN-5", ACTOR, "2027-01-09T09:00")
    latency = inbox.decision_latency(db)
    assert latency["decided"] == 4
    assert latency["median_hours"] == 20.0  # nearest-rank median of 10,20,30,100
    assert latency["p90_hours"] == 100.0
    assert latency["mean_hours"] == 40.0
    assert inbox.decision_latency(db, "purchase")["decided"] == 0
    assert inbox.decision_latency(db, "purchase")["median_hours"] is None
    workload = inbox.workload_by_approver(db)
    assert workload == [
        {
            "approver": "jo",
            "decisions": 4,
            "approvals": 3,
            "rejections": 1,
            "approval_rate_bps": 7500,
        }
    ]
    rates = inbox.approval_rates(db)
    general = rates["by_kind"][0]
    assert general["label"] == "general"
    assert general["requests"] == 5
    assert general["approved"] == 3
    assert general["approval_rate_bps"] == 7500
    by_requester = {row["label"]: row for row in rates["by_requester"]}
    assert by_requester["pat"]["approval_rate_bps"] == 7500
    assert by_requester[ACTOR]["approval_rate_bps"] is None


def test_bottleneck_states(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    workflow_instances.start_instance(
        db, ACTOR, "WI-1", "general", "GEN-1", started_at="2027-01-01T09:00"
    )
    workflow_instances.start_instance(
        db, ACTOR, "WI-2", "general", "GEN-2", started_at="2027-01-09T09:00"
    )
    workflow_instances.transition(db, ACTOR, "WI-2", "begin_review", at="2027-01-09T10:00")
    rows = inbox.bottleneck_states(db, AS_OF)
    assert rows[0]["state"] == "submitted"
    assert rows[0]["instances"] == 1
    assert rows[0]["average_wait_hours"] == 216.0
    assert rows[1]["state"] == "in_review"
    assert rows[1]["average_wait_hours"] == 23.0
    assert rows[0]["definition_code"] == "general"
