"""CLI leaves for workflow, approval, delegation, policy, sod and sla."""

from __future__ import annotations

import json

from conftest import Cli


def test_workflow_seed_list_show_validate(cli: Cli) -> None:
    cli.ok("workflow", "seed")
    cli.ok("workflow", "seed")  # idempotent
    cli.ok("workflow", "list")
    cli.ok("workflow", "list", "--entity-kind", "purchase", "--status", "active")
    cli.ok("workflow", "show", "purchase_approval")
    cli.ok("workflow", "validate", "purchase_approval")
    assert cli("workflow", "show", "missing_flow") == 2


def test_workflow_define_activate_start_transition(cli: Cli) -> None:
    spec = {
        "code": "quick",
        "name": "Quick",
        "entity_kind": "general",
        "states": [{"key": "open", "initial": True}, {"key": "done", "terminal": True}],
        "transitions": [
            {
                "from": "open",
                "to": "done",
                "action": "close",
                "guard_kind": "amount_at_most",
                "guard_value": "1000",
            }
        ],
    }
    cli.ok("workflow", "define", "--spec", json.dumps(spec))
    cli.ok("workflow", "activate", "quick")
    cli.ok(
        "workflow",
        "start",
        "--code",
        "WI-1",
        "--definition",
        "quick",
        "--entity",
        "GEN-1",
        "--context",
        '{"amount_cents": 500}',
        "--sla-hours",
        "24",
    )
    cli.ok("workflow", "actions", "WI-1")
    cli.ok("workflow", "instances", "--status", "active")
    cli.ok("workflow", "instances", "--entity-kind", "general", "--entity", "GEN-1")
    cli.ok("workflow", "transition", "WI-1", "--action", "close", "--note", "done")
    cli.ok("workflow", "history", "WI-1")
    assert cli("workflow", "transition", "WI-1", "--action", "close") == 2
    assert cli("workflow", "define", "--spec", "not json") == 2


def test_approval_flow_and_reports(cli: Cli) -> None:
    cli.ok("workflow", "seed")
    cli.ok(
        "approval",
        "request",
        "--code",
        "APR-1",
        "--kind",
        "general",
        "--entity",
        "GEN-1",
        "--amount-cents",
        "500",
        "--reason",
        "test",
    )
    cli.ok("approval", "list", "--status", "pending")
    cli.ok("approval", "show", "APR-1")
    # Requester (sam, the default actor) cannot decide in strict mode.
    assert cli("approval", "decide", "APR-1", "--decision", "approve") == 2
    cli.ok("approval", "decide", "APR-1", "--decision", "approve", actor="pat")
    cli.ok("approval", "workload")
    cli.ok("approval", "latency")
    cli.ok("approval", "rates")
    cli.ok("approval", "ageing", "--as-of", "2027-01-10T09:00")
    cli.ok("approval", "inbox", "--person", "pat", "--as-of", "2027-01-10T09:00")
    cli.ok("approval", "bottlenecks", "--as-of", "2027-01-10T09:00")
    cli.ok(
        "approval",
        "request",
        "--code",
        "APR-2",
        "--kind",
        "general",
        "--entity",
        "GEN-2",
        "--expires-on",
        "2099-01-01",
    )
    assert cli("approval", "expire", "--as-of", "2100-01-10") == 1
    cli.ok("approval", "request", "--code", "APR-3", "--kind", "general", "--entity", "GEN-3")
    cli.ok("approval", "withdraw", "APR-3", "--reason", "changed")


def test_delegation_and_policy_cli(cli: Cli) -> None:
    cli.ok("policy", "seed")
    cli.ok("policy", "list", "--kind", "purchase")
    cli.ok("policy", "explain", "--kind", "purchase", "--amount-cents", "500")
    cli.ok("policy", "retire", "GEN-STD")
    assert cli("policy", "explain", "--kind", "general", "--amount-cents", "5") == 1
    cli.ok(
        "policy",
        "create",
        "--code",
        "GEN-NEW",
        "--kind",
        "general",
        "--min-amount-cents",
        "0",
        "--required-approvals",
        "1",
    )
    cli.ok(
        "delegation",
        "create",
        "--code",
        "DEL-1",
        "--delegator",
        "boss",
        "--delegate",
        "pat",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2027-01-31",
    )
    cli.ok("delegation", "list", "--person", "pat")
    cli.ok("delegation", "active", "--person", "boss", "--on", "2027-01-15")
    cli.ok("delegation", "held", "--person", "pat", "--on", "2027-01-15")
    cli.ok(
        "delegation",
        "can-act",
        "--actor-person",
        "pat",
        "--for-person",
        "boss",
        "--kind",
        "purchase",
        "--amount-cents",
        "100",
        "--on",
        "2027-01-15",
    )
    assert (
        cli(
            "delegation",
            "can-act",
            "--actor-person",
            "jo",
            "--for-person",
            "boss",
            "--kind",
            "purchase",
            "--on",
            "2027-01-15",
        )
        == 1
    )
    assert cli("delegation", "expiring", "--as-of", "2027-01-25") == 1
    cli.ok("delegation", "revoke", "DEL-1")


def test_sod_and_sla_cli(cli: Cli) -> None:
    cli.ok("workflow", "seed")
    cli.ok("sod", "rules")
    cli.ok("sod", "strict-mode")
    cli.ok("sod", "strict-mode", "--set", "off")
    cli.ok("sod", "strict-mode", "--set", "on")
    cli.ok(
        "sod",
        "add",
        "--code",
        "SOD-X",
        "--kind",
        "general",
        "--action-a",
        "a.one",
        "--action-b",
        "a.two",
        "--severity",
        "warn",
    )
    cli.ok(
        "sod",
        "check",
        "--actor-person",
        "sam",
        "--kind",
        "general",
        "--entity",
        "GEN-1",
        "--action",
        "approval.decide",
    )
    cli.ok("sod", "violations", "--period-start", "2020-01-01", "--period-end", "2020-12-31")
    cli.ok("sod", "retire", "SOD-X")
    cli.ok("approval", "request", "--code", "APR-1", "--kind", "general", "--entity", "GEN-1")
    cli.ok("sla", "clocks", "--as-of", "2027-01-01T09:00")
    assert cli("sla", "breaches", "--as-of", "2100-01-01T09:00") == 1
    assert cli("sla", "escalate", "--as-of", "2100-01-01T09:00") == 1
    cli.ok("sla", "escalate", "--as-of", "2100-01-01T10:00")  # idempotent
    cli.ok("sla", "events", "--unacknowledged")
    cli.ok("sla", "ack", "--event-id", "1")
    assert cli("sla", "ack", "--event-id", "1") == 2
