"""Usage metering, revenue splits, reports and overview."""

from __future__ import annotations

import pytest

from addons_seed import (
    OVERAGE_CENTS,
    PLATFORM_CENTS,
    PUBLISHER_CENTS,
    SECOND,
    addons_world,
    installed,
    metered,
)
from conftest import ACTOR
from linenloop import (
    addons_metering,
    addons_overview,
    addons_reports,
    addons_revenue,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_metering_overage_is_exact(db: Database) -> None:
    metered(db)
    usage = addons_metering.get_usage(db, "USE-1")
    assert usage["calls"] == 12_500
    assert usage["overage_calls"] == 2500
    assert usage["overage_cents"] == OVERAGE_CENTS
    assert usage["status"] == "closed"
    summary = addons_metering.usage_summary(db, "ADD-ROUTE")
    assert summary["overage_cents"] == OVERAGE_CENTS
    assert summary["open_periods"] == 0


def test_metering_periods_cannot_overlap(db: Database) -> None:
    installed(db)
    addons_metering.record_usage(
        db, ACTOR, "USE-1", "INS-1", "2027-03-01", "2027-03-31", 100, 100, 2
    )
    with pytest.raises(ConflictError):
        addons_metering.record_usage(
            db, ACTOR, "USE-2", "INS-1", "2027-03-15", "2027-04-15", 100, 100, 2
        )
    usage = addons_metering.add_calls(db, ACTOR, "USE-1", 50)
    assert usage["calls"] == 150
    assert usage["overage_cents"] == 100
    with pytest.raises(ValidationError):
        addons_metering.close_usage(db, ACTOR, "USE-1", "2027-03-15")
    addons_metering.close_usage(db, ACTOR, "USE-1", "2027-04-01")
    with pytest.raises(StateError):
        addons_metering.add_calls(db, ACTOR, "USE-1", 1)


def test_under_allowance_meters_zero_overage(db: Database) -> None:
    installed(db)
    usage = addons_metering.record_usage(
        db, ACTOR, "USE-1", "INS-1", "2027-03-01", "2027-03-31", 900, 1000, 5
    )
    assert usage["overage_calls"] == 0
    assert usage["overage_cents"] == 0


def test_settlement_split_reconciles(db: Database) -> None:
    addons_world(db)
    row = addons_revenue.get_settlement(db, "SET-1")
    assert row["net_cents"] == 99_000
    assert row["publisher_cents"] == PUBLISHER_CENTS
    assert row["platform_cents"] == PLATFORM_CENTS
    assert row["publisher_cents"] + row["platform_cents"] == row["net_cents"]
    assert row["status"] == "paid"
    totals = addons_revenue.publisher_totals(db, "PUB-ACME")
    assert totals["paid_cents"] == PUBLISHER_CENTS
    assert totals["platform_cents"] == PLATFORM_CENTS


def test_settlement_second_person_and_dates(db: Database) -> None:
    metered(db)
    with pytest.raises(ValidationError):
        addons_revenue.prepare_settlement(
            db,
            ACTOR,
            "SET-X",
            "ADD-ROUTE",
            "2027-03-01",
            "2027-03-31",
            1000,
            refunds_cents=1001,
        )
    addons_revenue.prepare_settlement(
        db, ACTOR, "SET-1", "ADD-ROUTE", "2027-03-01", "2027-03-31", 100_000
    )
    with pytest.raises(ConflictError):
        addons_revenue.approve_settlement(db, ACTOR, "SET-1", "2027-04-02")
    with pytest.raises(StateError):
        addons_revenue.pay_settlement(db, ACTOR, "SET-1", "2027-04-03")
    addons_revenue.approve_settlement(db, SECOND, "SET-1", "2027-04-02")
    with pytest.raises(ValidationError):
        addons_revenue.pay_settlement(db, ACTOR, "SET-1", "2027-04-01")
    row = addons_revenue.pay_settlement(db, ACTOR, "SET-1", "2027-04-05")
    assert row["status"] == "paid"
    with pytest.raises(ConflictError):
        addons_revenue.prepare_settlement(
            db, ACTOR, "SET-2", "ADD-ROUTE", "2027-03-15", "2027-04-15", 5000
        )


def test_marketplace_and_risk_reports(db: Database) -> None:
    addons_world(db)
    rows = {row["group"]: row for row in addons_reports.marketplace_report(db)}
    assert rows["scheduling"]["published"] == 1
    assert rows["scheduling"]["enabled_installs"] == 1
    assert rows["scheduling"]["paid_publisher_cents"] == PUBLISHER_CENTS
    assert rows["reporting"]["listings"] == 0
    tiers = {row["group"]: row for row in addons_reports.marketplace_report(db, "tier")}
    assert tiers["verified"]["published"] == 1
    risks = addons_reports.risk_report(db, 4000)
    assert len(risks) == 1
    assert risks[0]["risk_bps"] == 4500
    assert risks[0]["headroom_bps"] == 1000
    assert addons_reports.risk_report(db, 5000) == []
    funnel = {row["status"]: row for row in addons_reports.review_funnel(db)}
    assert funnel["approved"]["reviews"] == 1
    assert funnel["approved"]["approval_rate_bps"] == 10_000


def test_overview_ready_world(db: Database) -> None:
    addons_world(db)
    digest = addons_overview.addons_overview(db, "2027-04-10")
    assert digest["ready"] is True
    assert digest["published_listings"] == 1
    assert digest["enabled_installations"] == 1
    assert digest["highest_risk_bps"] == 4500
    assert digest["paid_publisher_cents"] == PUBLISHER_CENTS
    assert digest["unpaid_settlements"] == 0


def test_overview_not_ready_when_unpaid(db: Database) -> None:
    metered(db)
    addons_revenue.prepare_settlement(
        db, ACTOR, "SET-1", "ADD-ROUTE", "2027-03-01", "2027-03-31", 100_000
    )
    addons_revenue.approve_settlement(db, SECOND, "SET-1", "2027-04-02")
    digest = addons_overview.addons_overview(db, "2027-04-10")
    assert digest["ready"] is False
    assert digest["unpaid_settlements"] == 1
    assert digest["unpaid_publisher_cents"] == 70_000
