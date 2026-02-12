"""Seed shapes for the leisure & sport round.

Actors are named per role because charge finalisation and peak
approval are second-person: sam creates, jo finalises and
approves. The numbers are chosen so the exact arithmetic lands
on hand-checkable values: a 16000 crowd at 2500 bps needs 4000
towels, a 400-towel day losing 20 is exactly the 500 bps limit,
the March towel driver splits 400/1000 across gym site and
stadium, and a peak plan of baseline 1000 at 15000 bps with a
1000 bps buffer requires exactly 1650 towels.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    leisure_charges,
    leisure_fixtures,
    leisure_gyms,
    leisure_memberships,
    leisure_passes,
    leisure_peak,
    leisure_spa,
    leisure_towels,
    leisure_turnaround,
    leisure_venues,
)
from linenloop.db import Database

SECOND = "jo"


def leisure_world(db: Database) -> None:
    """Stadium, spa, gym chain and site, tiers and three members."""
    leisure_venues.add_venue(
        db,
        ACTOR,
        "STAD-1",
        "Northgate Stadium",
        "stadium",
        20000,
        city="Northgate",
        hospitality_capacity=1000,
        changing_rooms=8,
    )
    leisure_venues.add_zone(db, ACTOR, "STAD-1", "North Stand", 8000, towel_points=4)
    leisure_venues.add_zone(db, ACTOR, "STAD-1", "South Stand", 7000, towel_points=3)
    leisure_venues.add_venue(db, ACTOR, "SPA-1", "Northgate Spa", "spa", 200, city="Northgate")
    leisure_gyms.add_chain(db, ACTOR, "FIT-1", "FitLife", region="north")
    leisure_gyms.add_site(
        db,
        ACTOR,
        "GYM-1",
        "FIT-1",
        "FitLife Central",
        100,
        city="Northgate",
        towel_points=2,
    )
    leisure_memberships.add_tier(
        db,
        ACTOR,
        "TIER-PRO",
        "FIT-1",
        "Pro",
        5000,
        towel_allowance=20,
        guest_passes=2,
        freeze_days=30,
    )
    leisure_memberships.add_tier(db, ACTOR, "TIER-BASIC", "FIT-1", "Basic", 3000, towel_allowance=8)
    for code, tier, ref in (
        ("MEM-1", "TIER-PRO", "MEMBER-001"),
        ("MEM-2", "TIER-PRO", "MEMBER-002"),
        ("MEM-3", "TIER-BASIC", "MEMBER-003"),
    ):
        leisure_memberships.add_membership(
            db, ACTOR, code, "GYM-1", tier, ref, "2027-01-01", ends_on="2027-12-31"
        )


def fixture_set(db: Database) -> None:
    """Two March fixtures: demand 4000 and 3000 towels."""
    leisure_fixtures.add_fixture(
        db,
        ACTOR,
        "FIX-1",
        "STAD-1",
        "Northgate v Rovers",
        "2027-03-06T15:00",
        "2027-03-06T17:00",
        expected_attendance=16000,
        towels_per_attendee_bps=2500,
    )
    leisure_fixtures.add_fixture(
        db,
        ACTOR,
        "FIX-2",
        "STAD-1",
        "Northgate v City",
        "2027-03-13T15:00",
        "2027-03-13T17:00",
        expected_attendance=12000,
        towels_per_attendee_bps=2500,
    )


def towel_programmes(db: Database) -> None:
    """Gym and stadium programmes with one March count each.

    The gym count loses exactly its 500 bps limit; the stadium
    count loses 400 bps against a 300 bps limit and breaches.
    """
    leisure_towels.add_programme(
        db,
        ACTOR,
        "TOW-GYM",
        "Gym bath towels",
        500,
        gym_site_code="GYM-1",
        exchange_fee_cents=50,
        loss_fee_cents=800,
        max_loss_bps=500,
    )
    leisure_towels.add_exchange_point(db, ACTOR, "TOW-GYM", "Reception", 300)
    leisure_towels.add_exchange_point(db, ACTOR, "TOW-GYM", "Pool deck", 200)
    leisure_towels.add_count(db, ACTOR, "CNT-1", "TOW-GYM", "2027-03-01", 400, 380, damaged_count=5)
    leisure_towels.add_programme(
        db,
        ACTOR,
        "TOW-STAD",
        "Stadium kit towels",
        5000,
        venue_code="STAD-1",
        item_kind="kit_towel",
        loss_fee_cents=1000,
        max_loss_bps=300,
    )
    leisure_towels.add_count(db, ACTOR, "CNT-2", "TOW-STAD", "2027-03-06", 1000, 960)


def spa_day(db: Database) -> None:
    """One treatment and ten sessions: 20/10/20 pieces, 9000 cents."""
    leisure_spa.add_treatment(
        db,
        ACTOR,
        "TRT-1",
        "SPA-1",
        "Deep tissue",
        duration_minutes=60,
        price_cents=12000,
        linen_fee_cents=900,
        towels_per_session=2,
        robes_per_session=1,
        sheets_per_session=2,
    )
    leisure_spa.add_sessions(db, ACTOR, "SES-1", "TRT-1", "2027-03-02", 10)


def turnaround_job(db: Database) -> None:
    """Matchday kits collected after FIX-1, due next evening."""
    leisure_turnaround.add_job(
        db,
        ACTOR,
        "JOB-1",
        "STAD-1",
        "2027-03-06T18:00",
        "2027-03-07T18:00",
        fixture_code="FIX-1",
        pieces=800,
        weight_grams=400000,
        value_cents=100000,
        penalty_bps_per_hour=250,
    )


def charge_run(db: Database, code: str = "CHG-1") -> None:
    """March pool of 14001 cents split 400/1000 by towels issued."""
    leisure_charges.add_charge_run(
        db, ACTOR, code, "2027-03-01", "2027-03-31", "towel_issued", 14001
    )


def season_pass(db: Database) -> None:
    """Two-fixture spring pass at 20000 cents."""
    leisure_passes.add_pass(
        db,
        ACTOR,
        "PASS-1",
        "STAD-1",
        "HOLDER-001",
        "2027-spring",
        "2027-03-01",
        "2027-05-31",
        2,
        price_cents=20000,
    )


def peak_plan(db: Database) -> None:
    """Covered March peak plan: required 1650, planned 1700."""
    leisure_peak.add_peak_plan(
        db,
        ACTOR,
        "PEAK-1",
        "STAD-1",
        "March peak",
        "2027-03-01",
        "2027-03-31",
        1000,
        1700,
        peak_multiplier_bps=15000,
        buffer_bps=1000,
    )
    leisure_peak.add_peak_day(db, ACTOR, "PEAK-1", "2027-03-06", 16000, 1000)


def full_world(db: Database) -> None:
    leisure_world(db)
    fixture_set(db)
    towel_programmes(db)
    spa_day(db)
    turnaround_job(db)
    season_pass(db)
    peak_plan(db)
