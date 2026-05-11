"""Seed shapes for the stay round: block, park, hall, pack.

Three properties share one customer and one active linen pack
(par two sets at 1800 cents, six pieces a set, 8400 cents of
replacement value a set) so every charge in the tests is
hand-checkable: an apartment turnover quotes 3600 cents, the
same turnover inside the park's summer season at 2500 bps peak
quotes 4500, and a fourteen-week term at 1200 cents a week
totals 16800. Actors are named per role because pack
activation, claim decisions and charge posting are
second-person: sam drafts and reports, jo approves and posts,
kim settles.
"""

from __future__ import annotations

from conftest import ACTOR, make_customer, make_item
from linenloop import (
    stay_bookings,
    stay_changeovers,
    stay_packs,
    stay_properties,
    stay_seasons,
    stay_terms,
)
from linenloop.db import Database

SECOND = "jo"
THIRD = "kim"


def seed_catalogue(db: Database) -> None:
    make_customer(db, code="STAY-CO", name="Stay Operator")
    make_item(db, code="SHT-Q", name="Queen sheet", replacement_cents=2400)
    make_item(
        db,
        code="TWL-B",
        name="Bath towel",
        rental_cents=60,
        replacement_cents=900,
        category="towel",
    )


def seed_properties(db: Database) -> None:
    """Apartment block, holiday park with open season, student hall."""
    stay_properties.add_property(
        db, ACTOR, "APT-1", "Harbour Apartments", "serviced_apartments", "STAY-CO"
    )
    stay_properties.add_unit(db, ACTOR, "APT-1A", "APT-1", "Flat 1A", "apartment", 4, bedrooms=2)
    stay_properties.add_unit(db, ACTOR, "APT-1B", "APT-1", "Studio 1B", "studio", 2)
    stay_properties.add_property(
        db, ACTOR, "PARK-1", "Dune Holiday Park", "holiday_park", "STAY-CO"
    )
    stay_properties.add_unit(db, ACTOR, "LDG-1", "PARK-1", "Lodge 1", "lodge", 6, bedrooms=3)
    stay_properties.add_unit(db, ACTOR, "PCH-1", "PARK-1", "Pitch 1", "pitch", 4)
    stay_seasons.add_season(
        db,
        ACTOR,
        "SUMMER-27",
        "PARK-1",
        "Summer 2027",
        "2027-06-01",
        "2027-08-31",
        peak_bps=2500,
    )
    stay_seasons.set_season_status(db, ACTOR, "SUMMER-27", "open")
    stay_properties.add_property(
        db, ACTOR, "HALL-1", "North Student Hall", "student_hall", "STAY-CO"
    )
    stay_properties.add_unit(db, ACTOR, "ENS-1", "HALL-1", "Ensuite 1", "ensuite_room", 1)
    stay_properties.add_unit(db, ACTOR, "SHR-1", "HALL-1", "Shared 1", "shared_room", 2)


def seed_pack(db: Database) -> None:
    """Active pack: par 2 sets, 1800 cents a set, 6 pieces a set."""
    stay_packs.add_pack(db, ACTOR, "PACK-1", "Standard stay pack", 1800, par_sets=2)
    stay_packs.add_pack_line(db, ACTOR, "PACK-1", "SHT-Q", 2)
    stay_packs.add_pack_line(db, ACTOR, "PACK-1", "TWL-B", 4)
    stay_packs.set_pack_status(db, SECOND, "PACK-1", "active", on="2027-01-15")


def seed_occupancy(db: Database) -> None:
    """Two bookings, their turnovers, and one active term contract."""
    stay_bookings.add_booking(db, ACTOR, "BK-1", "APT-1A", "GUEST-1", 3, "2027-07-01", "2027-07-05")
    stay_bookings.add_booking(db, ACTOR, "BK-2", "LDG-1", "GUEST-2", 5, "2027-07-03", "2027-07-10")
    stay_changeovers.add_changeover(
        db,
        ACTOR,
        "CO-1",
        "APT-1A",
        "PACK-1",
        "2027-07-05",
        "10:00",
        "12:00",
        "CREW-A",
        booking_code="BK-1",
    )
    stay_changeovers.add_changeover(
        db,
        ACTOR,
        "CO-2",
        "LDG-1",
        "PACK-1",
        "2027-07-10",
        "10:00",
        "13:00",
        "CREW-A",
        booking_code="BK-2",
    )
    stay_terms.add_term_contract(
        db,
        ACTOR,
        "TERM-1",
        "ENS-1",
        "RES-1",
        "2027-09-06",
        "2027-12-12",
        1200,
        deposit_cents=2400,
        guarantor_ref="GUAR-1",
    )
    stay_terms.set_term_status(db, ACTOR, "TERM-1", "active", on="2027-09-06")


def stay_world(db: Database) -> None:
    """Catalogue, three properties, active pack, live occupancy."""
    seed_catalogue(db)
    seed_properties(db)
    seed_pack(db)
    seed_occupancy(db)
