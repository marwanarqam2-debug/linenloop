"""Leisure venues, fixtures, gyms and memberships: exact bounds."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from leisure_seed import fixture_set, leisure_world
from linenloop import leisure_fixtures, leisure_gyms, leisure_memberships, leisure_venues
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_venue_zones_and_hospitality(db: Database) -> None:
    leisure_world(db)
    venue = leisure_venues.get_venue(db, "STAD-1")
    assert venue["hospitality_bps"] == 500
    assert venue["zone_capacity"] == 15000
    assert [zone["name"] for zone in venue["zones"]] == ["North Stand", "South Stand"]
    with pytest.raises(ConflictError, match="past venue STAD-1 capacity"):
        leisure_venues.add_zone(db, ACTOR, "STAD-1", "East Stand", 5001)
    with pytest.raises(ConflictError, match="already has a zone"):
        leisure_venues.add_zone(db, ACTOR, "STAD-1", "north stand", 100)
    with pytest.raises(ValidationError, match="hospitality capacity 201 exceeds"):
        leisure_venues.add_venue(
            db, ACTOR, "SPA-2", "Small Spa", "spa", 200, hospitality_capacity=201
        )
    with pytest.raises(ValidationError, match="venue kind must be one of"):
        leisure_venues.add_venue(db, ACTOR, "X-1", "Odd", "castle", 100)


def test_fixture_demand_overlap_and_completion(db: Database) -> None:
    leisure_world(db)
    fixture_set(db)
    fixture = leisure_fixtures.get_fixture(db, "FIX-1")
    assert fixture["demand_towels"] == 4000
    assert fixture["fill_bps"] == 8000
    with pytest.raises(ConflictError, match="already occupies venue STAD-1"):
        leisure_fixtures.add_fixture(
            db,
            ACTOR,
            "FIX-X",
            "STAD-1",
            "Clash",
            "2027-03-06T16:00",
            "2027-03-06T18:00",
            expected_attendance=100,
        )
    with pytest.raises(ValidationError, match="expected attendance 20001 exceeds"):
        leisure_fixtures.add_fixture(
            db,
            ACTOR,
            "FIX-Y",
            "STAD-1",
            "Too big",
            "2027-03-20T15:00",
            "2027-03-20T17:00",
            expected_attendance=20001,
        )
    completed = leisure_fixtures.complete_fixture(db, ACTOR, "FIX-1", 15001)
    # 15001 x 2500 bps = 3750.25 towels, ceiling 3751; fill 7501 bps
    # (15001/20000 = 7500.5, half away from zero).
    assert completed["demand_towels"] == 3751
    assert completed["fill_bps"] == 7501
    assert completed["status"] == "completed"
    with pytest.raises(StateError, match="only a live fixture completes"):
        leisure_fixtures.complete_fixture(db, ACTOR, "FIX-1", 100)
    demand = leisure_fixtures.fixture_demand(db, "2027-03-01", "2027-03-31")
    assert demand == [
        {
            "venue_code": "STAD-1",
            "fixtures": 2,
            "attendance": 27001,
            "demand_towels": 6751,
            "peak_fixture_towels": 3751,
        }
    ]


def test_venue_cannot_close_with_open_fixtures(db: Database) -> None:
    leisure_world(db)
    fixture_set(db)
    with pytest.raises(ConflictError, match="2 open fixture"):
        leisure_venues.set_venue_status(db, ACTOR, "STAD-1", "closed")
    leisure_fixtures.set_fixture_status(db, ACTOR, "FIX-1", "cancelled")
    leisure_fixtures.set_fixture_status(db, ACTOR, "FIX-2", "postponed")
    with pytest.raises(ConflictError, match="1 open fixture"):
        leisure_venues.set_venue_status(db, ACTOR, "STAD-1", "refurbishment")
    leisure_fixtures.set_fixture_status(db, ACTOR, "FIX-2", "cancelled")
    assert leisure_venues.set_venue_status(db, ACTOR, "STAD-1", "closed")["status"] == ("closed")
    with pytest.raises(StateError, match="cannot move from closed"):
        leisure_venues.set_venue_status(db, ACTOR, "STAD-1", "active")


def test_site_members_fees_and_tier_mix(db: Database) -> None:
    leisure_world(db)
    site = leisure_gyms.get_site(db, "GYM-1")
    assert site["active_members"] == 3
    assert site["monthly_fee_cents"] == 13000
    assert site["utilisation_bps"] == 300
    chain = leisure_gyms.get_chain(db, "FIT-1")
    assert chain["active_sites"] == 1
    assert chain["member_capacity"] == 100
    mix = leisure_memberships.tier_mix(db, "GYM-1")
    assert [(row["tier_code"], row["members"], row["share_bps"]) for row in mix] == [
        ("TIER-PRO", 2, 6667),
        ("TIER-BASIC", 1, 3333),
    ]
    assert mix[0]["towel_allowance"] == 40
    # Frozen members stop paying into the active total but keep
    # their place in the tier mix and against capacity.
    leisure_memberships.set_membership_status(db, ACTOR, "MEM-1", "frozen")
    assert leisure_gyms.get_site(db, "GYM-1")["monthly_fee_cents"] == 8000
    assert leisure_memberships.tier_mix(db, "GYM-1")[0]["members"] == 2


def test_membership_chain_capacity_and_duplicates(db: Database) -> None:
    leisure_world(db)
    leisure_gyms.add_chain(db, ACTOR, "FIT-2", "Rival Fitness")
    leisure_memberships.add_tier(db, ACTOR, "TIER-RIVAL", "FIT-2", "Rival", 4000)
    with pytest.raises(ValidationError, match="belongs to chain FIT-2"):
        leisure_memberships.add_membership(
            db, ACTOR, "MEM-X", "GYM-1", "TIER-RIVAL", "MEMBER-009", "2027-02-01"
        )
    with pytest.raises(ConflictError, match="already holds a live membership"):
        leisure_memberships.add_membership(
            db, ACTOR, "MEM-Y", "GYM-1", "TIER-BASIC", "MEMBER-001", "2027-02-01"
        )
    leisure_gyms.add_site(db, ACTOR, "GYM-2", "FIT-1", "FitLife Small", 1)
    leisure_memberships.add_membership(
        db, ACTOR, "MEM-4", "GYM-2", "TIER-BASIC", "MEMBER-004", "2027-02-01"
    )
    with pytest.raises(ConflictError, match="site GYM-2 is full"):
        leisure_memberships.add_membership(
            db, ACTOR, "MEM-5", "GYM-2", "TIER-BASIC", "MEMBER-005", "2027-02-01"
        )
    # Cancelling frees the place; the fee snapshot never moves.
    leisure_memberships.set_membership_status(db, ACTOR, "MEM-4", "cancelled")
    member = leisure_memberships.add_membership(
        db, ACTOR, "MEM-5", "GYM-2", "TIER-PRO", "MEMBER-005", "2027-02-02"
    )
    assert member["monthly_fee_cents"] == 5000
    assert member["towel_allowance"] == 20
    with pytest.raises(ValidationError, match="end precedes its start"):
        leisure_memberships.add_membership(
            db,
            ACTOR,
            "MEM-6",
            "GYM-1",
            "TIER-BASIC",
            "MEMBER-006",
            "2027-02-01",
            ends_on="2027-01-01",
        )
