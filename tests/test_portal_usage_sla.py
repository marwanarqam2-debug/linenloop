"""Portal usage reconciliation, SLA packs, notifications, overview."""

from __future__ import annotations

import pytest

from linenloop import portal_notifications, portal_overview, portal_sla, portal_usage
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from portal_seed import ACTOR, FEBRUARY, portal_world, sla_world


def test_usage_dashboard_reconciles_three_ways(db: Database) -> None:
    sla_world(db)
    result = portal_usage.usage_dashboard(db, "HTL-01", *FEBRUARY)
    assert result["deliveries"] == 2
    assert result["planned_pieces"] == 200
    assert result["delivered_pieces"] == 190
    assert result["collected_pieces"] == 80
    assert result["shortage_pieces"] == 10
    assert result["value_cents"] == 24000
    assert result["fill_rate_bps"] == 9500
    assert result["reconciled"] is True
    by_item = {row["dimension_key"]: row for row in result["by_item"]}  # type: ignore[attr-defined]
    assert by_item["SHT-Q"]["delivered_pieces"] == 140
    assert by_item["SHT-Q"]["value_cents"] == 21000
    assert by_item["TWL-B"]["delivered_pieces"] == 50
    assert by_item["TWL-B"]["value_cents"] == 3000
    by_site = result["by_site"]
    assert [row["dimension_key"] for row in by_site] == ["north"]  # type: ignore[attr-defined]
    by_month = result["by_month"]
    assert [row["dimension_key"] for row in by_month] == ["2027-02"]  # type: ignore[attr-defined]
    # Site filter to south sees nothing, and says so with zeros.
    south = portal_usage.usage_dashboard(db, "HTL-01", *FEBRUARY, site_code="south")
    assert south["deliveries"] == 0
    assert south["delivered_pieces"] == 0
    assert south["fill_rate_bps"] is None
    assert south["reconciled"] is True


def test_usage_snapshot_immutable_per_period(db: Database) -> None:
    sla_world(db)
    snapshot = portal_usage.snapshot_usage(db, ACTOR, "USE-2027-02", "HTL-01", *FEBRUARY)
    assert snapshot["delivered_pieces"] == 190
    assert snapshot["value_cents"] == 24000
    assert snapshot["reconciled"] == 1
    dimensions = {(row["dimension"], row["dimension_key"]) for row in snapshot["lines"]}  # type: ignore[attr-defined]
    assert dimensions == {
        ("site", "north"),
        ("item", "SHT-Q"),
        ("item", "TWL-B"),
        ("month", "2027-02"),
    }
    with pytest.raises(ConflictError, match="USE-2027-02 already covers"):
        portal_usage.snapshot_usage(db, ACTOR, "USE-AGAIN", "HTL-01", *FEBRUARY)
    listed = portal_usage.list_snapshots(db, "HTL-01")
    assert [row["code"] for row in listed] == ["USE-2027-02"]


def test_sla_pack_otif_shortages_and_credits(db: Database) -> None:
    sla_world(db)
    pack = portal_sla.generate_pack(db, ACTOR, "SLA-2027-02", "HTL-01", *FEBRUARY)
    assert pack["status"] == "draft"
    assert pack["deliveries"] == 2
    assert pack["on_time"] == 1
    assert pack["in_full"] == 1
    assert pack["otif"] == 0
    assert pack["otif_bps"] == 0
    assert pack["target_bps"] == 9500
    assert pack["meets_target"] == 0
    assert pack["planned_pieces"] == 200
    assert pack["delivered_pieces"] == 190
    assert pack["shortage_pieces"] == 10
    assert pack["short_lines"] == 1
    assert pack["credits_count"] == 1
    assert pack["credits_cents"] == 2400
    assert pack["credits_applied_cents"] == 2400
    lines = {row["delivery_code"]: row for row in pack["lines"]}  # type: ignore[attr-defined]
    assert lines["D-1"]["on_time"] == 1
    assert lines["D-1"]["in_full"] == 0
    assert lines["D-1"]["shortage_pieces"] == 10
    assert lines["D-2"]["on_time"] == 0
    assert lines["D-2"]["in_full"] == 1
    assert lines["D-2"]["completed_on"] == "2027-02-04"
    with pytest.raises(ConflictError, match="SLA-2027-02 already covers"):
        portal_sla.generate_pack(db, ACTOR, "SLA-AGAIN", "HTL-01", *FEBRUARY)
    published = portal_sla.publish_pack(db, ACTOR, "SLA-2027-02", "2027-03-05")
    assert published["status"] == "published"
    assert published["published_on"] == "2027-03-05"
    with pytest.raises(StateError, match="is already published"):
        portal_sla.publish_pack(db, ACTOR, "SLA-2027-02", "2027-03-06")


def test_sla_pack_empty_period_has_no_otif_and_cannot_publish(db: Database) -> None:
    portal_world(db)
    pack = portal_sla.generate_pack(db, ACTOR, "SLA-EMPTY", "HTL-01", "2027-03-01", "2027-03-31")
    assert pack["deliveries"] == 0
    assert pack["otif_bps"] is None
    assert pack["meets_target"] is None
    with pytest.raises(StateError, match="no completed deliveries"):
        portal_sla.publish_pack(db, ACTOR, "SLA-EMPTY", "2027-04-01")


def test_notification_preferences_and_queue_decisions(db: Database) -> None:
    portal_world(db)
    portal_notifications.set_preference(db, ACTOR, "ORD-1", "order_approved", "email", False)
    portal_notifications.set_preference(
        db, ACTOR, "APP-1", "order_approved", "email", True, digest="daily"
    )
    portal_notifications.set_preference(
        db,
        ACTOR,
        "ADM-1",
        "order_approved",
        "email",
        True,
        quiet_start="22:00",
        quiet_end="07:00",
    )
    result = portal_notifications.queue_notifications(
        db,
        ACTOR,
        "NTF-1",
        "HTL-01",
        "order_approved",
        "email",
        "Order PO-1 approved",
        "2027-02-02T23:30",
        reference_code="PO-1",
    )
    by_account = {row["account"]: row for row in result["notifications"]}  # type: ignore[attr-defined]
    assert by_account["ORD-1"]["status"] == "suppressed"
    assert by_account["ORD-1"]["reason"] == "preference off"
    assert by_account["APP-1"]["reason"] == "held for daily digest"
    assert by_account["ADM-1"]["reason"] == "quiet hours"
    # No preference row: email defaults on.
    assert by_account["ORD-2"]["status"] == "queued"
    assert by_account["VIEW-1"]["status"] == "queued"
    assert result["queued"] == 2
    assert result["suppressed"] == 3
    # SMS defaults off without a preference.
    sms = portal_notifications.queue_notifications(
        db,
        ACTOR,
        "NTF-2",
        "HTL-01",
        "order_approved",
        "sms",
        "Order PO-1 approved",
        "2027-02-02T10:00",
    )
    assert sms["queued"] == 0
    assert sms["suppressed"] == 5
    listed = portal_notifications.list_notifications(db, status="queued")
    assert [row["code"] for row in listed] == ["NTF-1-ORD-2", "NTF-1-VIEW-1"]
    prefs = portal_notifications.list_preferences(db, "ORD-1")
    assert prefs["preferences"][0]["enabled"] == 0  # type: ignore[index]
    assert prefs["preferences"][0]["digest"] == "off"  # type: ignore[index]


def test_notification_preference_validation(db: Database) -> None:
    portal_world(db)
    with pytest.raises(ValidationError, match="quiet hours need both"):
        portal_notifications.set_preference(
            db, ACTOR, "ORD-1", "order_approved", "email", True, quiet_start="22:00"
        )
    with pytest.raises(ValidationError, match="event kind must be one of"):
        portal_notifications.set_preference(db, ACTOR, "ORD-1", "party", "email", True)
    with pytest.raises(ValidationError, match="channel must be one of"):
        portal_notifications.queue_notifications(
            db,
            ACTOR,
            "NTF-X",
            "HTL-01",
            "order_approved",
            "pigeon",
            "hi",
            "2027-02-02T10:00",
        )


def test_overview_ready_and_gaps(db: Database) -> None:
    sla_world(db)
    portal_sla.generate_pack(db, ACTOR, "SLA-2027-02", "HTL-01", *FEBRUARY)
    portal_sla.publish_pack(db, ACTOR, "SLA-2027-02", "2027-03-05")
    result = portal_overview.portal_overview(db, "HTL-01", "2027-03-06")
    assert result["ready"] is True
    assert result["gaps"] == []
    assert result["active_accounts"] == 5
    assert result["orderers"] == 4
    assert result["approvers"] == 2
    assert result["rule_in_force"] == "RULE-1"
    assert result["policy_in_force"] == "POL-1"
    assert result["latest_sla_pack"]["code"] == "SLA-2027-02"  # type: ignore[index]
    assert result["latest_sla_pack"]["otif_bps"] == 0  # type: ignore[index]
    # Before the rule's effective date the portal is not ready.
    early = portal_overview.portal_overview(db, "HTL-01", "2026-12-01")
    assert early["ready"] is False
    assert early["gaps"] == ["no customer-wide ordering rule in force"]
