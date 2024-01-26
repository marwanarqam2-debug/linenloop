"""Spa/pool towel programmes, exchanges, counts and loss."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from hospitality_seed import OTHER, seed_hotel, seed_towel_programme
from linenloop import towel_counts, towel_exchanges, towel_points, towel_programmes, towel_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_programme_setup_and_activation_rules(db: Database) -> None:
    seed_hotel(db)
    towel_programmes.create_programme(
        db,
        ACTOR,
        "POOL-1",
        "HTL-01",
        "north",
        "NORTH",
        "Pool towels",
        "pool",
        200,
        60,
        1,
        "2027-03-01",
    )
    with pytest.raises(StateError) as exc:
        towel_programmes.set_programme_status(db, ACTOR, "POOL-1", "active")
    assert "no pool items" in exc.value.message
    towel_programmes.set_pool_item(db, ACTOR, "POOL-1", "TWL-B", 300, 80)
    programme = towel_programmes.set_programme_status(db, ACTOR, "POOL-1", "active")
    assert programme["pool"][0]["clean_on_hand"] == 300
    with pytest.raises(ValidationError):
        towel_programmes.create_programme(
            db,
            ACTOR,
            "POOL-2",
            "HTL-01",
            "north",
            "NORTH",
            "Bad",
            "pool",
            200,
            60,
            1,
            "2027-03-10",
            ends_on="2027-03-01",
        )
    with pytest.raises(ValidationError):
        towel_programmes.set_pool_item(db, ACTOR, "POOL-1", "TWL-B", 100, 101)


def test_pool_resize_bounds(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 150, 0, 0, 0, 90)
    # Clean shelf holds 50; shrinking by 100 would take guest pieces.
    with pytest.raises(ValidationError):
        towel_programmes.set_pool_item(db, ACTOR, "SPA-1", "TWL-B", 100, 10)
    grown = towel_programmes.set_pool_item(db, ACTOR, "SPA-1", "TWL-B", 260, 50)
    assert grown["pool"][0]["allocated_qty"] == 260
    assert grown["pool"][0]["clean_on_hand"] == 110
    assert grown["pool"][0]["in_use"] == 150


def test_exchange_conservation_and_bounds(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    exchange = towel_exchanges.record_exchange(
        db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 60, 0, 0, 0, 45
    )
    assert exchange["code"] == "EXC-0001"
    exchange = towel_exchanges.record_exchange(
        db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-03", 50, 55, 2, 3, 40
    )
    assert exchange["code"] == "EXC-0002"
    balances = towel_reports.pool_balances(db, "SPA-1")
    item = balances["items"][0]
    assert item["clean_on_hand"] == 90
    assert item["in_use"] == 50
    assert item["soiled_awaiting"] == 55
    assert item["lost_total"] == 3
    assert item["damaged_total"] == 2
    assert item["conservation_gap"] == 0
    assert balances["clean_cover_days_milli"] == 2250
    # Bounds: clean shelf, in-use returns, point capacity, empty move.
    with pytest.raises(ValidationError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-04", 91, 0, 0, 0, 10
        )
    with pytest.raises(ValidationError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-04", 0, 51, 0, 0, 10
        )
    towel_points.add_exchange_point(
        db, ACTOR, "SPA-SMALL", "SPA-1", "Small desk", "Level 2", 10, "2027-03-01"
    )
    with pytest.raises(ValidationError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-SMALL", "TWL-B", "2027-03-04", 11, 0, 0, 0, 10
        )
    with pytest.raises(ValidationError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-04", 0, 0, 0, 0, 10
        )
    with pytest.raises(ConflictError):
        towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "SHT-Q", "2027-03-04", 1, 0, 0, 0, 1)


def test_exchange_needs_active_programme_and_point(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    towel_programmes.set_programme_status(db, ACTOR, "SPA-1", "paused")
    with pytest.raises(StateError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 10, 0, 0, 0, 5
        )
    towel_programmes.set_programme_status(db, ACTOR, "SPA-1", "active")
    towel_points.set_exchange_point_status(db, ACTOR, "SPA-DESK", "closed")
    with pytest.raises(StateError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 10, 0, 0, 0, 5
        )
    towel_points.set_exchange_point_status(db, ACTOR, "SPA-DESK", "active")
    with pytest.raises(ValidationError):
        towel_exchanges.record_exchange(
            db, ACTOR, "SPA-DESK", "TWL-B", "2027-02-28", 10, 0, 0, 0, 5
        )


def test_replenishment_legs(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 60, 0, 0, 0, 45)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-03", 10, 55, 0, 0, 8)
    with pytest.raises(ValidationError):
        towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "collect_soiled", 56, "2027-03-03")
    towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "collect_soiled", 55, "2027-03-03")
    with pytest.raises(ValidationError):
        towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "deliver_washed", 56, "2027-03-04")
    towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "deliver_washed", 55, "2027-03-04")
    towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "deliver_new", 20, "2027-03-04")
    balances = towel_reports.pool_balances(db, "SPA-1")
    item = balances["items"][0]
    assert item["allocated_qty"] == 220
    assert item["clean_on_hand"] == 205
    assert item["in_use"] == 15
    assert item["conservation_gap"] == 0
    with pytest.raises(ValidationError):
        towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "teleport", 1, "2027-03-04")


def test_below_min_clean_and_loss_breach(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 100, 0, 0, 0, 80)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-03", 60, 90, 5, 5, 50)
    balances = towel_reports.pool_balances(db, "SPA-1")
    assert balances["below_min_items"] == ["TWL-B"]
    assert balances["items"][0]["clean_on_hand"] == 40
    report = towel_reports.loss_report(db, "2027-03-01", "2027-03-31")
    programme = report["programmes"][0]
    assert programme["issued"] == 160
    assert programme["lost"] == 5
    assert programme["loss_bps"] == 313
    assert programme["damage_bps"] == 313
    assert programme["breach"] is True
    assert report["breaches"] == ["SPA-1"]
    assert report["total_loss_charge_cents"] == 5 * 1200


def test_loss_report_empty_period(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    report = towel_reports.loss_report(db, "2027-01-01", "2027-01-31")
    assert report["programmes"] == []
    assert report["breaches"] == []
    assert report["total_loss_charge_cents"] == 0


def test_count_approve_shortfall_becomes_loss(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 60, 0, 0, 0, 45)
    with pytest.raises(ValidationError):
        towel_counts.record_count(db, ACTOR, "SPA-1", "TWL-B", "2027-03-03", 135, 60, 0)
    count = towel_counts.record_count(
        db, ACTOR, "SPA-1", "TWL-B", "2027-03-03", 135, 60, 0, "shelf short"
    )
    assert count["code"] == "CNT-0001"
    assert count["variance_pieces"] == -5
    assert count["book_clean"] == 140
    with pytest.raises(StateError):
        towel_counts.record_count(db, ACTOR, "SPA-1", "TWL-B", "2027-03-03", 140, 60, 0)
    with pytest.raises(StateError):
        towel_counts.decide_count(db, ACTOR, "CNT-0001", approve=True)
    decided = towel_counts.decide_count(db, OTHER, "CNT-0001", approve=True)
    assert decided["status"] == "approved"
    balances = towel_reports.pool_balances(db, "SPA-1")
    assert balances["items"][0]["clean_on_hand"] == 135
    assert balances["items"][0]["lost_total"] == 5
    assert balances["items"][0]["conservation_gap"] == 0
    summary = towel_counts.count_summary(db, "SPA-1")
    assert summary["approved_variance_pieces"] == -5
    assert summary["undecided"] == 0


def test_count_reject_and_surplus(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    count = towel_counts.record_count(
        db, ACTOR, "SPA-1", "TWL-B", "2027-03-03", 205, 0, 0, "found a bale"
    )
    assert count["variance_pieces"] == 5
    with pytest.raises(ValidationError):
        towel_counts.decide_count(db, OTHER, str(count["code"]), approve=False)
    rejected = towel_counts.decide_count(
        db, OTHER, str(count["code"]), approve=False, reason="bale was pool stock"
    )
    assert rejected["status"] == "rejected"
    assert towel_reports.pool_balances(db, "SPA-1")["items"][0]["allocated_qty"] == 200
    count = towel_counts.record_count(
        db, ACTOR, "SPA-1", "TWL-B", "2027-03-04", 205, 0, 0, "found a bale"
    )
    towel_counts.decide_count(db, OTHER, str(count["code"]), approve=True)
    balances = towel_reports.pool_balances(db, "SPA-1")
    assert balances["items"][0]["allocated_qty"] == 205
    assert balances["items"][0]["clean_on_hand"] == 205


def test_count_stale_book_refused(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    count = towel_counts.record_count(db, ACTOR, "SPA-1", "TWL-B", "2027-03-03", 200, 0, 0)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-03", 10, 0, 0, 0, 5)
    with pytest.raises(StateError) as exc:
        towel_counts.decide_count(db, OTHER, str(count["code"]), approve=True)
    assert "recount" in exc.value.message


def test_end_programme_needs_pieces_home(db: Database) -> None:
    seed_hotel(db)
    seed_towel_programme(db)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 10, 0, 0, 0, 5)
    with pytest.raises(StateError):
        towel_programmes.set_programme_status(db, ACTOR, "SPA-1", "ended")
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-03", 0, 10, 0, 0, 0)
    towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "collect_soiled", 10, "2027-03-03")
    with pytest.raises(StateError):
        towel_programmes.set_programme_status(db, ACTOR, "SPA-1", "ended")
    towel_exchanges.replenish(db, ACTOR, "SPA-1", "TWL-B", "deliver_washed", 10, "2027-03-04")
    ended = towel_programmes.set_programme_status(db, ACTOR, "SPA-1", "ended")
    assert ended["status"] == "ended"
    with pytest.raises(StateError):
        towel_points.add_exchange_point(
            db, ACTOR, "SPA-2", "SPA-1", "Late", "Level 2", 10, "2027-03-05"
        )
