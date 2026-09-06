"""SoD rules, strict mode, conflict checks and violation reports."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_chemco, make_plant
from linenloop import approval_decisions, approvals, purchase_orders, sod, workflow_seed
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError


def test_strict_mode_defaults_on_and_toggles(db: Database) -> None:
    assert sod.strict_actor_mode(db) is True
    result = sod.set_strict_actor_mode(db, ACTOR, False)
    assert result["strict_actor_mode"] is False
    assert sod.strict_actor_mode(db) is False
    sod.set_strict_actor_mode(db, ACTOR, True)
    assert sod.strict_actor_mode(db) is True
    assert sod.get_setting(db, "missing", "fallback") == "fallback"


def test_add_rule_validation_and_duplicates(db: Database) -> None:
    rule = sod.add_sod_rule(
        db, ACTOR, "SOD-1", "purchase", "purchase_order.create", "purchase_order.approve"
    )
    assert rule["severity"] == "block"
    with pytest.raises(StateError, match="already pairs"):
        sod.add_sod_rule(
            db, ACTOR, "SOD-2", "purchase", "purchase_order.approve", "purchase_order.create"
        )
    with pytest.raises(ValidationError, match="two different actions"):
        sod.add_sod_rule(db, ACTOR, "SOD-3", "purchase", "x.y", "x.y")
    with pytest.raises(ValidationError, match="severity"):
        sod.add_sod_rule(db, ACTOR, "SOD-3", "purchase", "x.y", "x.z", "shout")
    retired = sod.retire_sod_rule(db, ACTOR, "SOD-1")
    assert retired["status"] == "retired"
    # Retiring frees the pair.
    sod.add_sod_rule(
        db,
        ACTOR,
        "SOD-2",
        "purchase",
        "purchase_order.create",
        "purchase_order.approve",
        severity="warn",
    )
    assert [r["code"] for r in sod.list_sod_rules(db, status="active")] == ["SOD-2"]


def _order(db: Database) -> None:
    make_plant(db)
    make_chemco(db)
    purchase_orders.create_purchase_order(db, ACTOR, "PO-1", "CHEMCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", 2)


def test_check_sod_finds_creator(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    _order(db)
    conflicts = sod.check_sod(db, ACTOR, "purchase", "PO-1", "purchase_order.approve")
    assert len(conflicts) == 1
    assert conflicts[0]["rule_code"] == "SOD-PUR-CREATE-APPROVE"
    assert conflicts[0]["conflicting_action"] == "purchase_order.create"
    assert conflicts[0]["sources"] == ["audit_log"]
    assert sod.check_sod(db, "pat", "purchase", "PO-1", "purchase_order.approve") == []
    with pytest.raises(StateError, match="segregation of duties"):
        sod.require_sod_clear(db, ACTOR, "purchase", "PO-1", "purchase_order.approve")
    sod.set_strict_actor_mode(db, ACTOR, False)
    warnings = sod.require_sod_clear(db, ACTOR, "purchase", "PO-1", "purchase_order.approve")
    assert len(warnings) == 1


def test_warn_severity_never_blocks(db: Database) -> None:
    sod.add_sod_rule(
        db, ACTOR, "SOD-W", "general", "approval.request", "approval.decide", severity="warn"
    )
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1")
    warnings = sod.require_sod_clear(db, ACTOR, "general", "GEN-1", "approval.decide")
    assert [w["severity"] for w in warnings] == ["warn"]


def test_request_decide_pair_via_decisions_table(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    sod.set_strict_actor_mode(db, ACTOR, False)
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1", required_approvals=2)
    approval_decisions.decide(db, ACTOR, "APR-1", "approve")  # allowed, non-strict
    # Now deciding again would conflict on both audit and decisions.
    conflicts = sod.check_sod(db, ACTOR, "general", "GEN-1", "approval.request")
    assert conflicts
    assert "approval_decisions" in conflicts[0]["sources"]


def test_violations_report(db: Database) -> None:
    workflow_seed.seed_workflows(db, ACTOR)
    sod.set_strict_actor_mode(db, ACTOR, False)
    approvals.request_approval(db, ACTOR, "APR-1", "general", "GEN-1")
    approval_decisions.decide(db, ACTOR, "APR-1", "approve")
    # Audit rows are stamped today (utc_now), so query a wide period.
    rows = sod.sod_violations(db, "2020-01-01", "2100-01-01")
    request_rows = [r for r in rows if r["rule_code"] == "SOD-REQ-DECIDE"]
    assert len(request_rows) == 1
    assert request_rows[0]["actor"] == ACTOR
    assert request_rows[0]["actions"] == ["approval.decide", "approval.request"]
    assert sod.sod_violations(db, "2020-01-01", "2020-12-31") == []


def test_seed_rules_idempotent(db: Database) -> None:
    first = sod.seed_default_sod_rules(db, ACTOR)
    assert len(first["created"]) == 4
    second = sod.seed_default_sod_rules(db, ACTOR)
    assert second["created"] == []
    assert len(second["skipped"]) == 4
    kinds = {row["kind"] for row in sod.list_sod_rules(db)}
    assert kinds == {"purchase", "credit", "contract", "all"}
