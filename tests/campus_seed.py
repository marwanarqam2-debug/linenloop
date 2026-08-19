"""Seed shapes for the campus round: estate, kit, credit, charges.

One university (crew 300 beds/day) with an autumn term arriving
2027-09-13 and departing 2027-12-17, two halls -- HALL-A 200 beds,
180 occupied, 1000 bps spare, twice-weekly changes, par 198, 360
weekly washes; HALL-B 100 beds, 50 occupied, 2000 bps spare, par
60 -- an arrival wave turning HALL-A's 180 beds over four days at
45 a day confirmed by jo, a rugby team of 22 with 30 kit sets at
4500 cents and 5000 bps damage whose fixture returns 20, loses 1
and damages 1 for a 6750-cent charge, a fitting session booked 45
of 60 and attended by 40, a credit account topped up 5000 and
spent 1250 leaving 3750, lost kit found 2027-09-15 claimable to
2027-10-15, and a 23000-cent charge run on occupancy splitting
18000 to HALL-A and 5000 to HALL-B. A boarding school stands by
for cross-institution refusals.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    campus_charges,
    campus_credits,
    campus_fittings,
    campus_fixtures,
    campus_halls,
    campus_institutions,
    campus_lost,
    campus_teams,
    campus_waves,
)
from linenloop.db import Database

SECOND = "jo"
KIT_CHARGE_CENTS = 6750
CREDIT_BALANCE_CENTS = 3750


def institution(db: Database) -> None:
    campus_institutions.add_institution(
        db, ACTOR, "UNI-1", "Northgate University", "university", 300, city="Northgate"
    )
    campus_institutions.add_institution(db, ACTOR, "SCH-1", "Ashfield School", "boarding", 100)


def term(db: Database) -> None:
    campus_institutions.add_term(
        db,
        ACTOR,
        "TERM-AUT",
        "UNI-1",
        "Autumn 2027",
        "2027-09-20",
        "2027-12-10",
        "2027-09-13",
        "2027-12-17",
    )


def halls(db: Database) -> None:
    campus_halls.add_hall(
        db,
        ACTOR,
        "HALL-A",
        "UNI-1",
        "Ashworth Hall",
        200,
        occupied_beds=180,
        spare_bps=1000,
        changes_per_week=2,
    )
    campus_halls.add_hall(
        db,
        ACTOR,
        "HALL-B",
        "UNI-1",
        "Birch Hall",
        100,
        occupied_beds=50,
        spare_bps=2000,
        changes_per_week=1,
    )


def estate(db: Database) -> None:
    institution(db)
    term(db)
    halls(db)


def arrival_wave(db: Database) -> None:
    campus_waves.add_wave(
        db,
        ACTOR,
        "WAVE-ARR",
        "TERM-AUT",
        "HALL-A",
        "arrival",
        "2027-09-13",
        "2027-09-16",
        180,
    )
    campus_waves.move_wave(db, SECOND, "WAVE-ARR", "confirmed", on="2027-09-10")


def team(db: Database) -> None:
    campus_teams.add_team(
        db, ACTOR, "TEAM-RUG", "UNI-1", "Northgate Rugby", "rugby", 22, 30, 4500, 5000
    )


def returned_fixture(db: Database) -> None:
    campus_fixtures.add_fixture(db, ACTOR, "FIX-1", "TEAM-RUG", "OPP-CITY", "2027-10-02", 22)
    campus_fixtures.issue_fixture(db, ACTOR, "FIX-1", "2027-10-01")
    campus_fixtures.return_fixture(db, ACTOR, "FIX-1", 20, 1, 1, "2027-10-03")


def fitting(db: Database) -> None:
    campus_fittings.add_fitting(db, ACTOR, "FIT-1", "UNI-1", "INTAKE-2027", "2027-09-14", 60)
    campus_fittings.book_fitting(db, ACTOR, "FIT-1", 45, "2027-09-01")
    campus_fittings.move_fitting(db, ACTOR, "FIT-1", "completed", on="2027-09-14", attended=40)


def credit_account(db: Database) -> None:
    campus_credits.open_account(db, ACTOR, "ACC-1", "UNI-1", "STU-1", "2027-09-13")
    campus_credits.top_up(db, ACTOR, "ACC-1", 5000, "2027-09-13", reference="CARD-9")
    campus_credits.spend(db, ACTOR, "ACC-1", 1250, "2027-09-20", reference="WASH-1")


def lost_item(db: Database) -> None:
    campus_lost.add_lost(
        db,
        ACTOR,
        "LOST-1",
        "UNI-1",
        "kit",
        "Rugby shirt, number 7",
        "2027-09-15",
        window_days=30,
        hall_code="HALL-A",
    )


def charge_run(db: Database) -> None:
    campus_charges.add_charge_run(
        db,
        ACTOR,
        "CHG-1",
        "UNI-1",
        "Autumn laundry",
        "hall_occupied",
        "2027-09-20",
        "2027-12-10",
        23000,
        term_code="TERM-AUT",
    )


def campus_world(db: Database) -> None:
    estate(db)
    arrival_wave(db)
    team(db)
    returned_fixture(db)
    fitting(db)
    credit_account(db)
    lost_item(db)
    charge_run(db)


def settled_world(db: Database) -> None:
    """The world with every readiness debt cleared."""
    campus_world(db)
    campus_fixtures.settle_fixture(db, ACTOR, "FIX-1", "paid", "2027-10-05")
    campus_lost.claim_lost(db, ACTOR, "LOST-1", "STU-7", "2027-09-20")
    campus_charges.approve_charge_run(db, SECOND, "CHG-1", "2027-12-11")
    campus_charges.post_charge_run(db, ACTOR, "CHG-1", "2027-12-12")
