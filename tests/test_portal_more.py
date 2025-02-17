"""Portal depth: capped suggestions, month splits, leaf coverage, warnings."""

from __future__ import annotations

import pytest

from conftest import Cli, make_item
from linenloop import (
    health_portal,
    portal_accounts,
    portal_approvals,
    portal_delegations,
    portal_notifications,
    portal_orders,
    portal_rules,
    portal_sla,
    portal_suggest,
    portal_usage,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from portal_seed import ACTOR, FEBRUARY, account, february_deliveries, portal_world, sla_world

PLACED = "2027-02-01T10:00"
DELIVERY = "2027-02-03"


def test_suggestion_capped_at_line_maximum(db: Database) -> None:
    portal_world(db)
    portal_rules.set_rule_line(db, ACTOR, "RULE-1", "TWL-B", 5, 50, pack_multiple=5)
    result = portal_suggest.suggest_order(db, "ORD-1", "C-1", PLACED)
    lines = {row["item_code"]: row for row in result["lines"]}  # type: ignore[attr-defined]
    # Uncounted towels suggest full par 200, capped at the line max 50.
    assert lines["TWL-B"]["suggested_qty"] == 50
    assert lines["TWL-B"]["adjustments"] == "capped_at_maximum"
    assert result["total_pieces"] == 150
    assert result["within_total_bounds"] is True


def test_order_create_respects_rule_line_bounds(db: Database) -> None:
    portal_world(db)
    portal_rules.set_rule_line(
        db, ACTOR, "RULE-1", "SHT-Q", 10, 120, pack_multiple=10, par_override=80
    )
    with pytest.raises(ValidationError, match="outside 10-120"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 130}
        )
    with pytest.raises(ValidationError, match="not a multiple of pack 10"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 15}
        )
    order = portal_orders.create_order(
        db, ACTOR, "PO-1", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 20}
    )
    # Par snapshot is the rule-line override, not the contract par.
    assert order["lines"][0]["par_level"] == 80  # type: ignore[index]
    assert order["lines"][0]["suggested_qty"] == 80  # type: ignore[index]


def test_stock_count_scope_and_latest_wins(db: Database) -> None:
    portal_world(db)
    portal_suggest.record_stock_count(db, ACTOR, "CNT-1", "ORD-1", "C-1", "SHT-Q", 90, "2027-01-20")
    portal_suggest.record_stock_count(db, ACTOR, "CNT-2", "ORD-1", "C-1", "SHT-Q", 70, "2027-01-30")
    # A count after the placement date does not leak backwards.
    portal_suggest.record_stock_count(db, ACTOR, "CNT-3", "ORD-1", "C-1", "SHT-Q", 5, "2027-02-02")
    result = portal_suggest.suggest_order(db, "ORD-1", "C-1", PLACED)
    lines = {row["item_code"]: row for row in result["lines"]}  # type: ignore[attr-defined]
    assert lines["SHT-Q"]["on_hand"] == 70
    assert lines["SHT-Q"]["counted_on"] == "2027-01-30"
    with pytest.raises(StateError, match="viewer"):
        portal_suggest.record_stock_count(
            db, ACTOR, "CNT-4", "VIEW-1", "C-1", "SHT-Q", 1, "2027-01-30"
        )
    make_item(db, code="NAP-1", name="Napkin", category="napkin", rental_cents=10)
    with pytest.raises(ValidationError, match="not on contract"):
        portal_suggest.record_stock_count(
            db, ACTOR, "CNT-4", "ORD-1", "C-1", "NAP-1", 1, "2027-01-30"
        )


def test_usage_month_split_reconciles(db: Database) -> None:
    portal_world(db)
    february_deliveries(db)
    result = portal_usage.usage_dashboard(db, "HTL-01", "2027-01-01", "2027-02-28")
    assert result["delivered_pieces"] == 190
    assert result["reconciled"] is True
    months = {row["dimension_key"]: row for row in result["by_month"]}  # type: ignore[attr-defined]
    assert set(months) == {"2027-02"}
    january = portal_usage.usage_dashboard(db, "HTL-01", "2027-01-01", "2027-01-31")
    assert january["deliveries"] == 0
    assert january["by_item"] == []
    with pytest.raises(ValidationError, match="period end must not be before"):
        portal_usage.usage_dashboard(db, "HTL-01", "2027-02-28", "2027-02-01")


def test_sla_site_scope_and_list(db: Database) -> None:
    sla_world(db)
    pack = portal_sla.generate_pack(db, ACTOR, "SLA-NORTH", "HTL-01", *FEBRUARY, site_code="north")
    assert pack["site_code"] == "north"
    assert pack["deliveries"] == 2
    south = portal_sla.generate_pack(db, ACTOR, "SLA-SOUTH", "HTL-01", *FEBRUARY, site_code="south")
    assert south["deliveries"] == 0
    assert south["otif_bps"] is None
    listed = portal_sla.list_packs(db, "HTL-01", status="draft")
    assert [row["code"] for row in listed] == ["SLA-NORTH", "SLA-SOUTH"]


def test_policy_retire_then_auto_approve(db: Database) -> None:
    portal_world(db)
    portal_delegations.retire_policy(db, ACTOR, "POL-1")
    assert [row["code"] for row in portal_delegations.list_policies(db, "HTL-01")] == ["POL-1"]
    portal_orders.create_order(
        db,
        ACTOR,
        "PO-1",
        "ORD-1",
        "C-1",
        PLACED,
        DELIVERY,
        {"SHT-Q": 50, "TWL-B": 100},
    )
    submitted = portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    assert submitted["status"] == "approved"
    assert submitted["auto_approved"] == 1
    with pytest.raises(StateError, match="is already retired"):
        portal_delegations.retire_policy(db, ACTOR, "POL-1")


def test_close_blocked_by_live_delegation(db: Database) -> None:
    portal_world(db)
    account(db, "ORD-3", "orderer")
    portal_delegations.add_delegation(
        db, ACTOR, "DEL-1", "APP-1", "ORD-3", "2027-02-01", "2027-02-28", 5000, "leave"
    )
    assert [row["code"] for row in portal_delegations.list_delegations(db, "ORD-3")] == ["DEL-1"]
    with pytest.raises(ConflictError, match="live delegation"):
        portal_accounts.set_account_status(db, ACTOR, "APP-1", "closed")
    portal_delegations.revoke_delegation(db, ACTOR, "DEL-1", "2027-02-10")
    closed = portal_accounts.set_account_status(db, ACTOR, "APP-1", "closed")
    assert closed["status"] == "closed"


def test_quiet_hours_wrap_midnight(db: Database) -> None:
    portal_world(db)
    portal_notifications.set_preference(
        db,
        ACTOR,
        "ORD-1",
        "delivery_short",
        "in_app",
        True,
        quiet_start="22:00",
        quiet_end="07:00",
    )
    early = portal_notifications.queue_notifications(
        db,
        ACTOR,
        "NTF-E",
        "HTL-01",
        "delivery_short",
        "in_app",
        "Short delivery",
        "2027-02-02T06:30",
    )
    by_account = {row["account"]: row for row in early["notifications"]}  # type: ignore[attr-defined]
    assert by_account["ORD-1"]["reason"] == "quiet hours"
    midday = portal_notifications.queue_notifications(
        db,
        ACTOR,
        "NTF-M",
        "HTL-01",
        "delivery_short",
        "in_app",
        "Short delivery",
        "2027-02-02T12:00",
    )
    by_account = {row["account"]: row for row in midday["notifications"]}  # type: ignore[attr-defined]
    assert by_account["ORD-1"]["status"] == "queued"
    with pytest.raises(ConflictError, match="code already exists"):
        portal_notifications.queue_notifications(
            db,
            ACTOR,
            "NTF-M",
            "HTL-01",
            "delivery_short",
            "in_app",
            "again",
            "2027-02-02T12:00",
        )


def test_health_warnings_for_open_work(db: Database) -> None:
    portal_world(db)
    account(db, "INV-1", "viewer", activate=False)
    portal_orders.create_order(
        db,
        ACTOR,
        "PO-1",
        "ORD-1",
        "C-1",
        PLACED,
        DELIVERY,
        {"SHT-Q": 50, "TWL-B": 100},
    )
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    portal_notifications.queue_notifications(
        db,
        ACTOR,
        "NTF-1",
        "HTL-01",
        "order_submitted",
        "email",
        "Submitted",
        "2027-02-01T11:00",
    )
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = {c["name"]: c for c in health_portal.portal_checks(db, tables)}
    assert checks["portal_accounts_invited"]["status"] == "warn"
    assert checks["portal_notifications_queued"]["status"] == "warn"
    assert checks["portal_orders_draft"]["status"] == "ok"
    assert checks["portal_approval_segregation"]["status"] == "ok"


def test_remaining_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(cli.path)
    db.migrate()
    sla_world(db)
    db.close()
    capsys.readouterr()
    assert cli("portal", "account-list", "--customer-code", "HTL-01") == 0
    assert "ORD-1" in capsys.readouterr().out
    assert cli("portal", "rule-list", "--status", "active") == 0
    assert "RULE-1" in capsys.readouterr().out
    assert cli("portal", "rule-show", "RULE-1") == 0
    assert "cutoff_time=14:00" in capsys.readouterr().out
    assert cli("portal", "policy-list") == 0
    assert "POL-1" in capsys.readouterr().out
    assert (
        cli(
            "portal",
            "stock-count",
            "--code",
            "CNT-1",
            "--account",
            "ORD-1",
            "--contract",
            "C-1",
            "--item",
            "SHT-Q",
            "--on-hand",
            "63",
            "--counted-on",
            "2027-01-30",
        )
        == 0
    )
    assert "on_hand=63" in capsys.readouterr().out
    assert (
        cli(
            "portal",
            "delegation-add",
            "--code",
            "DEL-1",
            "--from-account",
            "APP-1",
            "--to-account",
            "ORD-2",
            "--valid-from",
            "2027-02-01",
            "--valid-to",
            "2027-02-28",
            "--max-cents",
            "5000",
            "--reason",
            "leave",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("portal", "delegation-revoke", "DEL-1", "--on", "2027-02-10") == 0
    assert "status=revoked" in capsys.readouterr().out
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
            PLACED,
            "--delivery-on",
            DELIVERY,
            "--lines",
            "SHT-Q=10",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("portal", "order-list", "--status", "draft") == 0
    assert "PO-1" in capsys.readouterr().out
    assert (
        cli(
            "portal",
            "order-cancel",
            "PO-1",
            "--account",
            "ORD-1",
            "--reason",
            "changed",
            "--on",
            "2027-02-01",
        )
        == 0
    )
    assert "status=cancelled" in capsys.readouterr().out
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
    assert cli("portal", "sla-publish", "SLA-2027-02", "--on", "2027-03-05") == 0
    assert "status=published" in capsys.readouterr().out
    assert cli("portal", "pref-list", "--account", "ORD-1") == 0
    capsys.readouterr()
    assert cli("portal", "policy-retire", "POL-1") == 0
    assert "status=retired" in capsys.readouterr().out
    assert cli("portal", "rule-retire", "RULE-1") == 0
    assert "status=retired" in capsys.readouterr().out
    assert (
        cli(
            "portal",
            "grant-add",
            "--account",
            "ORD-1",
            "--site",
            "south",
            "--access",
            "view",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "portal",
            "grant-revoke",
            "--account",
            "ORD-1",
            "--site",
            "south",
            "--on",
            "2027-02-01",
        )
        == 0
    )


def test_overview_names_each_gap(db: Database) -> None:
    from linenloop import portal_overview
    from portal_seed import hotel

    hotel(db)
    result = portal_overview.portal_overview(db, "HTL-01", "2027-02-01")
    assert result["ready"] is False
    assert result["gaps"] == [
        "no active portal account",
        "no active account can place orders",
        "no active account can approve orders",
        "no customer-wide ordering rule in force",
    ]
    assert result["active_accounts"] == 0
    assert result["latest_sla_pack"] is None
    assert result["queued_notifications"] == 0


def test_order_list_filters_and_account_access(db: Database) -> None:
    portal_world(db)
    portal_orders.create_order(db, ACTOR, "PO-1", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 10})
    portal_orders.create_order(db, ACTOR, "PO-2", "ADM-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 20})
    by_account = portal_orders.list_orders(db, account_code="ORD-1")
    assert [row["code"] for row in by_account] == ["PO-1"]
    drafts = portal_orders.list_orders(db, "HTL-01", status="draft")
    assert [row["code"] for row in drafts] == ["PO-1", "PO-2"]
    with pytest.raises(ValidationError, match="status must be one of"):
        portal_orders.list_orders(db, status="shipped")
    access = portal_accounts.account_access(db, "ADM-1")
    assert access == {
        "account": "ADM-1",
        "customer_code": "HTL-01",
        "site_code": None,
        "role": "admin",
        "access": "approve",
    }


def test_submit_before_placement_refused(db: Database) -> None:
    portal_world(db)
    portal_orders.create_order(db, ACTOR, "PO-1", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 10})
    with pytest.raises(ValidationError, match="before the placement date"):
        portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-01-31")
    submitted = portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    assert submitted["submitted_on"] == "2027-02-01"
    assert submitted["decided_on"] == "2027-02-01"


def test_decide_before_submission_refused(db: Database) -> None:
    portal_world(db)
    portal_orders.create_order(
        db,
        ACTOR,
        "PO-1",
        "ORD-1",
        "C-1",
        PLACED,
        DELIVERY,
        {"SHT-Q": 50, "TWL-B": 100},
    )
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-02")
    with pytest.raises(ValidationError, match="before submission"):
        portal_approvals.decide_order(db, ACTOR, "PO-1", "APP-1", "approved", "2027-02-01")
    pending = portal_approvals.pending_approvals(db, "HTL-01", "2027-02-02")
    assert [row["overdue"] for row in pending] == [False, False]
    assert pending[0]["requester"] == "ORD-1"
    assert pending[0]["total_cents"] == 13500


def test_rule_effective_window_resolution(db: Database) -> None:
    from datetime import date

    portal_world(db)
    portal_rules.retire_rule(db, ACTOR, "RULE-1")
    portal_rules.add_rule(
        db,
        ACTOR,
        "RULE-2",
        "HTL-01",
        "mon,tue,wed,thu,fri",
        "06:00",
        "18:00",
        "14:00",
        2,
        10,
        500,
        5,
        300,
        "2027-03-01",
        effective_to="2027-03-31",
        pack_multiple=5,
    )
    customer_id = int(db.query_one("SELECT id FROM customers WHERE code = 'HTL-01'")["id"])  # type: ignore[index]
    contract_id = int(db.query_one("SELECT id FROM contracts WHERE code = 'C-1'")["id"])  # type: ignore[index]
    resolved = portal_rules.resolve_rule(db, customer_id, None, contract_id, date(2027, 3, 15))
    assert resolved["code"] == "RULE-2"
    with pytest.raises(StateError, match="no portal ordering rule in force"):
        portal_rules.resolve_rule(db, customer_id, None, contract_id, date(2027, 4, 1))
