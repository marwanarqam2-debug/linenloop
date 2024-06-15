"""Groups, central billing splits, menu seasons and scorecard."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from foodbev_seed import (
    make_audit,
    make_group,
    make_programme,
    make_second_programme,
    seed_restaurant,
)
from linenloop import fb_billing, fb_groups, fb_seasons, foodbev_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _seed_both(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_second_programme(db)


def test_group_shares_and_split_preview(db: Database) -> None:
    _seed_both(db)
    group = make_group(db)
    assert group["shares_complete"] is True
    assert group["share_bps_total"] == 10000
    preview = fb_groups.split_preview(db, "GRP-1", 10001)
    assert [ln["amount_cents"] for ln in preview["lines"]] == [6001, 4000]
    assert preview["total_cents"] == 10001


def test_group_member_guards(db: Database) -> None:
    _seed_both(db)
    fb_groups.add_group(db, ACTOR, "GRP-1", "Bistro group", "RST-01", 10000)
    fb_groups.add_group_member(db, ACTOR, "GRP-1", "RST-01", "main", 7000, "2027-01-01")
    with pytest.raises(ConflictError, match="shares would total"):
        fb_groups.add_group_member(db, ACTOR, "GRP-1", "RST-02", "north", 4000, "2027-01-01")
    with pytest.raises(ConflictError, match="not 10000"):
        fb_groups.split_preview(db, "GRP-1", 5000)
    fb_groups.add_group(db, ACTOR, "GRP-2", "Other group", "RST-02", 0)
    with pytest.raises(ConflictError, match="already belongs"):
        fb_groups.add_group_member(db, ACTOR, "GRP-2", "RST-01", "main", 10000, "2027-01-01")
    with pytest.raises(ConflictError, match="active member"):
        fb_groups.set_group_status(db, ACTOR, "GRP-1", "closed")
    fb_groups.remove_group_member(db, ACTOR, "GRP-1", "RST-01", "main", "2027-03-01")
    closed = fb_groups.set_group_status(db, ACTOR, "GRP-1", "closed")
    assert closed["status"] == "closed"


def test_billing_run_exact_split(db: Database) -> None:
    """Week of 2027-01-04..10: PROG-1 serves 6 days x 41130 = 246780,
    PROG-2 serves 5 days x 8500 = 42500; usage 289280, 5% discount
    14464, net 274816 allocated by usage (234441/40375), fixed fee
    10000 by shares (6000/4000); lines 240441 + 44375 = 284816."""
    _seed_both(db)
    make_group(db)
    run = fb_billing.create_billing_run(
        db, ACTOR, "BILL-1", "GRP-1", "2027-01-04", "2027-01-10", 500
    )
    assert run["usage_cents"] == 289280
    assert run["discount_cents"] == 14464
    assert run["total_cents"] == 284816
    assert run["reconciled"] is True
    lines = {ln["site_code"]: ln for ln in run["lines"]}
    assert lines["main"]["usage_cents"] == 246780
    assert lines["main"]["discount_cents"] == 12339
    assert lines["main"]["fixed_fee_cents"] == 6000
    assert lines["main"]["total_cents"] == 240441
    assert lines["north"]["total_cents"] == 44375
    finalised = fb_billing.set_billing_run_status(db, ACTOR, "BILL-1", "finalised")
    assert finalised["status"] == "finalised"
    with pytest.raises(ConflictError, match="already finalised"):
        fb_billing.create_billing_run(db, ACTOR, "BILL-2", "GRP-1", "2027-01-08", "2027-01-14", 0)


def test_billing_refusals(db: Database) -> None:
    _seed_both(db)
    fb_groups.add_group(db, ACTOR, "GRP-1", "Bistro group", "RST-01", 10000)
    fb_groups.add_group_member(db, ACTOR, "GRP-1", "RST-01", "main", 6000, "2027-01-01")
    with pytest.raises(ConflictError, match="not 10000"):
        fb_billing.create_billing_run(db, ACTOR, "BILL-1", "GRP-1", "2027-01-04", "2027-01-10", 0)
    with pytest.raises(ValidationError):
        fb_billing.create_billing_run(db, ACTOR, "BILL-1", "GRP-1", "2027-01-10", "2027-01-04", 0)


def test_season_forecast_and_overlap(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_seasons.add_season(
        db,
        ACTOR,
        "SEA-1",
        "PROG-1",
        "Terrace",
        "terrace",
        "2027-06-01",
        "2027-06-30",
        12000,
    )
    fb_seasons.set_season_line(db, ACTOR, "SEA-1", "NAP-1", 15000)
    fb_seasons.set_season_status(db, ACTOR, "SEA-1", "active")
    forecast = fb_seasons.forecast(db, "PROG-1", "2027-05-31", "2027-06-02")
    days = {d["date"]: d for d in forecast["days"]}
    assert days["2027-05-31"]["season_code"] is None
    assert days["2027-05-31"]["covers"] == 100
    assert days["2027-05-31"]["par_total_pieces"] == 867
    # 120 covers: tablecloth 198, napkin 540 x 1.5 = 810, kitchen 303.
    assert days["2027-06-01"]["covers"] == 120
    assert days["2027-06-01"]["par_total_pieces"] == 1311
    assert days["2027-06-01"]["daily_cost_cents"] == 56130
    assert forecast["peak_par_pieces"] == 1311
    fb_seasons.add_season(
        db,
        ACTOR,
        "SEA-2",
        "PROG-1",
        "Overlap",
        "festive",
        "2027-06-15",
        "2027-07-15",
        11000,
    )
    with pytest.raises(ConflictError, match="already covers"):
        fb_seasons.set_season_status(db, ACTOR, "SEA-2", "active")
    with pytest.raises(ValidationError, match="at most 93 days"):
        fb_seasons.forecast(db, "PROG-1", "2027-01-01", "2027-12-31")


def test_season_line_must_be_on_programme(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_seasons.add_season(
        db,
        ACTOR,
        "SEA-1",
        "PROG-1",
        "Terrace",
        "terrace",
        "2027-06-01",
        "2027-06-30",
        12000,
    )
    with pytest.raises(ConflictError, match="not on programme"):
        fb_seasons.set_season_line(db, ACTOR, "SEA-1", "JKT-1", 12000)
    with pytest.raises(StateError):
        fb_seasons.set_season_status(db, ACTOR, "SEA-1", "draft")


def test_site_scorecard_attention(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)
    card = foodbev_reports.site_scorecard(db, "RST-01", "main", "2027-02-01", "2027-02-28")
    assert card["par_total_pieces"] == 867
    assert card["daily_cost_cents"] == 41130
    assert card["missing_bps"] is None  # nothing issued: stated, not zero
    assert card["latest_hygiene"] is None
    assert "no_completed_hygiene_audit" in card["attention"]


def test_group_summary(db: Database) -> None:
    _seed_both(db)
    make_group(db)
    fb_billing.create_billing_run(db, ACTOR, "BILL-1", "GRP-1", "2027-01-04", "2027-01-10", 500)
    summary = foodbev_reports.group_summary(db, "GRP-1", "2027-01-15")
    assert summary["active_members"] == 2
    assert summary["shares_complete"] is True
    assert summary["active_programmes"] == 2
    assert summary["latest_billing_run"]["total_cents"] == 284816
    ranking = foodbev_reports.programme_ranking(db)
    assert [r["code"] for r in ranking] == ["PROG-1", "PROG-2"]
    assert ranking[0]["cost_per_cover_cents"] == 411  # 41130 / 100, half-up


def test_billing_cancel_then_recreate(db: Database) -> None:
    _seed_both(db)
    make_group(db)
    fb_billing.create_billing_run(db, ACTOR, "BILL-1", "GRP-1", "2027-01-04", "2027-01-10", 500)
    cancelled = fb_billing.set_billing_run_status(db, ACTOR, "BILL-1", "cancelled")
    assert cancelled["status"] == "cancelled"
    # A cancelled run does not block the period; a draft may be repriced.
    rerun = fb_billing.create_billing_run(
        db, ACTOR, "BILL-2", "GRP-1", "2027-01-04", "2027-01-10", 0
    )
    assert rerun["discount_cents"] == 0
    assert rerun["total_cents"] == 289280 + 10000
    assert [r["code"] for r in fb_billing.list_billing_runs(db, group_code="GRP-1")] == [
        "BILL-1",
        "BILL-2",
    ]


def test_member_leave_breaks_shares_until_restated(db: Database) -> None:
    _seed_both(db)
    make_group(db)
    fb_groups.remove_group_member(db, ACTOR, "GRP-1", "RST-02", "north", "2027-03-01")
    group = fb_groups.get_group(db, "GRP-1")
    assert group["shares_complete"] is False
    assert group["share_bps_total"] == 6000
    with pytest.raises(ConflictError, match="not 10000"):
        fb_billing.create_billing_run(db, ACTOR, "BILL-1", "GRP-1", "2027-03-01", "2027-03-07", 0)
    # The site may now join another group.
    fb_groups.add_group(db, ACTOR, "GRP-2", "North group", "RST-02", 0)
    joined = fb_groups.add_group_member(db, ACTOR, "GRP-2", "RST-02", "north", 10000, "2027-03-02")
    assert joined["shares_complete"] is True


def test_group_float_fee_refused(db: Database) -> None:
    seed_restaurant(db)
    with pytest.raises(ValidationError, match="integer cents"):
        fb_groups.add_group(db, ACTOR, "GRP-F", "Float", "RST-01", 10.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="positive"):
        fb_groups.add_group(db, ACTOR, "GRP-1", "Group", "RST-01", 0)
        fb_groups.add_group_member(db, ACTOR, "GRP-1", "RST-01", "main", 0, "2027-01-01")


def test_season_ended_forecasts_at_base(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_seasons.add_season(
        db,
        ACTOR,
        "SEA-1",
        "PROG-1",
        "Terrace",
        "terrace",
        "2027-06-01",
        "2027-06-30",
        12000,
    )
    fb_seasons.set_season_status(db, ACTOR, "SEA-1", "active")
    fb_seasons.set_season_status(db, ACTOR, "SEA-1", "ended")
    forecast = fb_seasons.forecast(db, "PROG-1", "2027-06-01", "2027-06-01")
    assert forecast["days"][0]["season_code"] is None
    assert forecast["days"][0]["covers"] == 100
    assert [s["code"] for s in fb_seasons.list_seasons(db, programme_code="PROG-1")] == ["SEA-1"]


def test_scorecard_with_service_and_loss(db: Database) -> None:
    from linenloop import fb_loss, fb_service

    seed_restaurant(db)
    make_programme(db)
    fb_service.record_service_day(db, ACTOR, "SD-1", "PROG-1", "2027-02-01", 100, 200)
    fb_service.close_service_day(db, ACTOR, "SD-1", 198, 0, 2)
    fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-1",
        "PROG-1",
        "NAP-1",
        "lost",
        2,
        "2027-02-01",
        "2027-02-02",
        10000,
    )
    card = foodbev_reports.site_scorecard(db, "RST-01", "main", "2027-02-01", "2027-02-28")
    assert card["covers_actual"] == 100
    assert card["missing_bps"] == 100
    assert card["loss_pending_cents"] == 1200
    assert card["open_service_days"] == 0
