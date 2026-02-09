"""Towel programmes, spa linen and turnaround: reconciliation."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from leisure_seed import fixture_set, leisure_world, spa_day, towel_programmes, turnaround_job
from linenloop import leisure_spa, leisure_towels, leisure_turnaround
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_programme_owner_and_points(db: Database) -> None:
    leisure_world(db)
    towel_programmes(db)
    programme = leisure_towels.get_programme(db, "TOW-GYM")
    assert programme["owner_kind"] == "gym_site"
    assert programme["owner_code"] == "GYM-1"
    assert programme["point_par"] == 500
    with pytest.raises(ConflictError, match="past programme TOW-GYM par 500"):
        leisure_towels.add_exchange_point(db, ACTOR, "TOW-GYM", "Studio", 1)
    with pytest.raises(ValidationError, match="exactly one owner"):
        leisure_towels.add_programme(
            db, ACTOR, "TOW-X", "Both", 100, venue_code="STAD-1", gym_site_code="GYM-1"
        )
    with pytest.raises(ValidationError, match="exactly one owner"):
        leisure_towels.add_programme(db, ACTOR, "TOW-Y", "Neither", 100)


def test_count_reconciliation_and_limit(db: Database) -> None:
    leisure_world(db)
    towel_programmes(db)
    gym = leisure_towels.get_count(db, "CNT-1")
    assert gym["lost_count"] == 20
    assert gym["loss_bps"] == 500
    assert gym["exceeds_limit"] == 0  # at the limit is not over it
    assert gym["exchange_charge_cents"] == 20000
    assert gym["loss_charge_cents"] == 16000
    assert gym["total_charge_cents"] == 36000
    stadium = leisure_towels.get_count(db, "CNT-2")
    assert stadium["loss_bps"] == 400
    assert stadium["exceeds_limit"] == 1
    assert stadium["total_charge_cents"] == 40000
    with pytest.raises(ValidationError, match="returned 401 exceeds issued 400"):
        leisure_towels.add_count(db, ACTOR, "CNT-X", "TOW-GYM", "2027-03-02", 400, 401)
    with pytest.raises(ValidationError, match="damaged 11 exceeds returned 10"):
        leisure_towels.add_count(
            db, ACTOR, "CNT-Y", "TOW-GYM", "2027-03-02", 100, 10, damaged_count=11
        )
    with pytest.raises(ValidationError, match="issued 501 exceeds programme"):
        leisure_towels.add_count(db, ACTOR, "CNT-Z", "TOW-GYM", "2027-03-02", 501, 501)


def test_loss_report_ranks_worst_first(db: Database) -> None:
    leisure_world(db)
    towel_programmes(db)
    rows = leisure_towels.loss_report(db, "2027-03-01", "2027-03-31")
    assert [(row["programme_code"], row["loss_bps"], row["over_limit"]) for row in rows] == [
        ("TOW-GYM", 500, False),
        ("TOW-STAD", 400, True),
    ]
    assert rows[0]["issued"] == 400
    assert rows[1]["breaches"] == 1
    assert leisure_towels.loss_report(db, "2027-04-01", "2027-04-30") == []


def test_spa_recipe_and_report(db: Database) -> None:
    leisure_world(db)
    spa_day(db)
    treatment = leisure_spa.get_treatment(db, "TRT-1")
    assert treatment["pieces_per_session"] == 5
    assert treatment["linen_share_bps"] == 750
    rows = leisure_spa.spa_report(db, "2027-03-01", "2027-03-31")
    assert rows == [
        {
            "venue_code": "SPA-1",
            "treatment_code": "TRT-1",
            "sessions": 10,
            "towels_used": 20,
            "robes_used": 10,
            "sheets_used": 20,
            "linen_charge_cents": 9000,
            "pieces_used": 50,
        }
    ]
    with pytest.raises(ValidationError, match="treatments run at a spa"):
        leisure_spa.add_treatment(
            db, ACTOR, "TRT-X", "STAD-1", "Bowl massage", towels_per_session=1
        )
    with pytest.raises(ValidationError, match="at least one piece"):
        leisure_spa.add_treatment(db, ACTOR, "TRT-Y", "SPA-1", "Air treatment")
    with pytest.raises(ConflictError, match="already offers deep tissue"):
        leisure_spa.add_treatment(db, ACTOR, "TRT-Z", "SPA-1", "deep tissue", towels_per_session=1)


def test_turnaround_late_penalty(db: Database) -> None:
    leisure_world(db)
    fixture_set(db)
    turnaround_job(db)
    job = leisure_turnaround.get_job(db, "JOB-1")
    assert job["promised_minutes"] == 1440
    assert job["late"] is False
    leisure_turnaround.move_job(db, ACTOR, "JOB-1", "washing")
    leisure_turnaround.move_job(db, ACTOR, "JOB-1", "ready")
    delivered = leisure_turnaround.move_job(
        db, ACTOR, "JOB-1", "delivered", returned_at="2027-03-07T20:30"
    )
    # 26.5 hours out, 150 minutes late: 3 part-hours at 250 bps
    # of 100000 cents is 750 bps, exactly 7500 cents.
    assert delivered["turnaround_minutes"] == 1590
    assert delivered["late_minutes"] == 150
    assert delivered["penalty_cents"] == 7500
    assert delivered["late"] is True
    rows = leisure_turnaround.turnaround_report(db, "2027-03-01", "2027-03-31")
    assert rows[0]["jobs"] == 1
    assert rows[0]["on_time"] == 0
    assert rows[0]["on_time_bps"] == 0
    assert rows[0]["average_turnaround_minutes"] == 1590
    assert rows[0]["penalty_cents"] == 7500
    with pytest.raises(StateError, match="cannot move from delivered"):
        leisure_turnaround.move_job(db, ACTOR, "JOB-1", "washing")


def test_turnaround_cross_checks(db: Database) -> None:
    leisure_world(db)
    fixture_set(db)
    with pytest.raises(ValidationError, match="precedes fixture FIX-1 end"):
        leisure_turnaround.add_job(
            db,
            ACTOR,
            "JOB-X",
            "STAD-1",
            "2027-03-06T16:00",
            "2027-03-07T16:00",
            fixture_code="FIX-1",
        )
    with pytest.raises(ValidationError, match="is at venue STAD-1, not SPA-1"):
        leisure_turnaround.add_job(
            db,
            ACTOR,
            "JOB-Y",
            "SPA-1",
            "2027-03-06T18:00",
            "2027-03-07T18:00",
            fixture_code="FIX-1",
        )
    with pytest.raises(ValidationError, match="due moment must be after collection"):
        leisure_turnaround.add_job(
            db, ACTOR, "JOB-Z", "STAD-1", "2027-03-06T18:00", "2027-03-06T18:00"
        )
    turnaround_job(db)
    with pytest.raises(ValidationError, match="delivery needs --returned-at"):
        leisure_turnaround.move_job(db, ACTOR, "JOB-1", "delivered")
    with pytest.raises(StateError, match="cannot move from collected to delivered"):
        leisure_turnaround.move_job(db, ACTOR, "JOB-1", "delivered", returned_at="2027-03-07T10:00")
