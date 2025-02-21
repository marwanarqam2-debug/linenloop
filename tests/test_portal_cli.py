"""Portal CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from linenloop.db import Database
from portal_seed import FEBRUARY, portal_world, sla_world


def seed(cli: Cli, sla: bool = False) -> None:
    db = Database(cli.path)
    db.migrate()
    if sla:
        sla_world(db)
    else:
        portal_world(db)
    db.close()


def test_order_flow_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "order-create",
            "--code",
            "PO-1",
            "--account",
            "ORD-1",
            "--contract",
            "C-1",
            "--placed-at",
            "2027-02-01T10:00",
            "--delivery-on",
            "2027-02-03",
            "--lines",
            "SHT-Q=50,TWL-B=100",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "total_pieces=150" in out
    assert "total_cents=135.00" in out  # money renders as units in text
    assert cli("portal", "order-submit", "PO-1", "--on", "2027-02-01") == 0
    assert "status=pending_approval" in capsys.readouterr().out
    assert (
        cli(
            "portal",
            "approval-decide",
            "PO-1",
            "--account",
            "APP-1",
            "--decision",
            "approved",
            "--on",
            "2027-02-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "approval-decide",
            "PO-1",
            "--account",
            "ADM-1",
            "--decision",
            "approved",
            "--on",
            "2027-02-02",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("--json", "portal", "order-show", "PO-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["total_cents"] == 13500
    assert [step["decided_by"] for step in payload["approval_steps"]] == ["APP-1", "ADM-1"]


def test_negative_answers_exit_1(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli, sla=True)
    capsys.readouterr()
    # SLA pack below target.
    assert (
        cli(
            "portal",
            "sla-generate",
            "--code",
            "SLA-2027-02",
            "--customer-code",
            "HTL-01",
            "--period-start",
            FEBRUARY[0],
            "--period-end",
            FEBRUARY[1],
        )
        == 0
    )
    capsys.readouterr()
    assert cli("portal", "sla-show", "SLA-2027-02") == 1
    assert "otif_bps=0" in capsys.readouterr().out
    # Overview before the rule is in force.
    assert cli("portal", "overview", "--customer-code", "HTL-01", "--as-of", "2026-12-01") == 1
    assert "ready=False" in capsys.readouterr().out
    assert cli("portal", "overview", "--customer-code", "HTL-01", "--as-of", "2027-03-01") == 0
    capsys.readouterr()
    # Pending approvals overdue, then escalation raises them.
    assert (
        cli(
            "portal",
            "order-create",
            "--code",
            "PO-9",
            "--account",
            "ORD-1",
            "--contract",
            "C-1",
            "--placed-at",
            "2027-02-01T10:00",
            "--delivery-on",
            "2027-02-03",
            "--lines",
            "SHT-Q=50,TWL-B=100",
        )
        == 0
    )
    assert cli("portal", "order-submit", "PO-9", "--on", "2027-02-01") == 0
    capsys.readouterr()
    assert cli("portal", "approval-pending", "--as-of", "2027-02-04") == 1
    assert "overdue=True" in capsys.readouterr().out
    assert cli("portal", "approval-escalate", "--as-of", "2027-02-04") == 1
    assert "count=2" in capsys.readouterr().out
    assert cli("portal", "approval-escalate", "--as-of", "2027-02-05") == 0


def test_unusable_input_exit_2_and_actor_required(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("portal", "order-show", "NOPE") == 2
    capsys.readouterr()
    # Placement outside the window.
    assert (
        cli(
            "portal",
            "order-create",
            "--code",
            "PO-X",
            "--account",
            "ORD-1",
            "--contract",
            "C-1",
            "--placed-at",
            "2027-02-01T23:00",
            "--delivery-on",
            "2027-02-03",
            "--lines",
            "SHT-Q=10",
        )
        == 2
    )
    capsys.readouterr()
    # No actor on a mutation is exit 2, never an anonymous write.
    assert (
        cli(
            "portal",
            "account-add",
            "--code",
            "NEW-1",
            "--customer-code",
            "HTL-01",
            "--name",
            "Nia",
            "--email",
            "nia@harbour.example",
            "--role",
            "viewer",
            actor=None,
        )
        == 2
    )


def test_account_rule_and_notification_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "account-add",
            "--code",
            "NEW-1",
            "--customer-code",
            "HTL-01",
            "--name",
            "Nia",
            "--email",
            "nia@harbour.example",
            "--role",
            "orderer",
            "--site",
            "north",
            "--on",
            "2027-01-04",
        )
        == 0
    )
    assert "status=invited" in capsys.readouterr().out
    assert cli("portal", "account-status", "NEW-1", "--status", "active") == 0
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "grant-add",
            "--account",
            "NEW-1",
            "--site",
            "south",
            "--access",
            "view",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("--json", "portal", "account-show", "NEW-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["grants"] == [{"site_code": "south", "access": "view", "status": "active"}]
    assert (
        cli(
            "portal",
            "rule-line-set",
            "--rule",
            "RULE-1",
            "--item",
            "SHT-Q",
            "--min-qty",
            "10",
            "--max-qty",
            "120",
            "--pack",
            "10",
            "--par",
            "80",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "pref-set",
            "--account",
            "ORD-1",
            "--event",
            "order_approved",
            "--channel",
            "email",
            "--state",
            "off",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "notify-queue",
            "--prefix",
            "NTF-1",
            "--customer-code",
            "HTL-01",
            "--event",
            "order_approved",
            "--channel",
            "email",
            "--subject",
            "Approved",
            "--queued-at",
            "2027-02-02T10:00",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "suppressed=1" in out
    assert cli("portal", "notify-list", "--status", "queued") == 0
    assert "NTF-1-APP-1" in capsys.readouterr().out


def test_usage_dashboard_leaf_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli, sla=True)
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "portal",
            "usage-dashboard",
            "--customer-code",
            "HTL-01",
            "--period-start",
            FEBRUARY[0],
            "--period-end",
            FEBRUARY[1],
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["delivered_pieces"] == 190
    assert payload["value_cents"] == 24000
    assert payload["reconciled"] is True
    assert (
        cli(
            "portal",
            "usage-snapshot",
            "--code",
            "USE-2027-02",
            "--customer-code",
            "HTL-01",
            "--period-start",
            FEBRUARY[0],
            "--period-end",
            FEBRUARY[1],
        )
        == 0
    )
    assert "reconciled=1" in capsys.readouterr().out
    # Suggest with no counts: full par, inside total bounds, exit 0.
    assert (
        cli(
            "portal",
            "suggest",
            "--account",
            "ORD-1",
            "--contract",
            "C-1",
            "--placed-at",
            "2027-02-01T10:00",
        )
        == 0
    )
    assert "total_pieces=300" in capsys.readouterr().out
