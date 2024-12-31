"""Shared seeding for the events and leisure tests, in one place.

Everything seeds through the real domain paths, so the figures are
the ones production code produces:

* package FEST-PACK at 250 attendees: 100 towels (rental 60c,
  deposit 200c), 25 sheets (150c/500c), 250 napkins (25c/50c);
  rental total 16,000c, line deposits 45,000c, 10% buffer, so the
  required deposit hold is exactly 49,500c;
* delivery count short 10 napkins (240 of 250); collection count
  grades towel 86 good/4 minor/2 major/8 lost, sheet 23/1/0/1,
  napkin 220/10/0/10, so damage is 3,250c and loss 11,400c;
* collection window overruns 40 minutes at 2,500c per started
  hour, so late fees are 2,500c and graded charges total 17,150c;
* settlement total 33,150c; forfeiting 17,150c and releasing
  32,350c resolves the 49,500c hold exactly, balance due 16,000c.
"""

from __future__ import annotations

from linenloop import (
    events_bookings,
    events_counts,
    events_deposits,
    events_packages,
    events_towels,
    events_venues,
    events_windows,
)
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.items import add_item

ACTOR = "sam"
REVIEWER = "rue"
RENTAL_CENTS = 16_000
DEPOSIT_REQUIRED_CENTS = 49_500
DAMAGE_CENTS = 3_250
LOSS_CENTS = 11_400
LATE_FEE_CENTS = 2_500
CHARGES_CENTS = 17_150
SETTLEMENT_TOTAL_CENTS = 33_150


def catalogue(db: Database) -> None:
    add_customer(db, ACTOR, "FEST-01", "Riverside Festivals", "other")
    add_item(db, ACTOR, "TOWEL-E", "Event towel", "towel", 50, 800)
    add_item(db, ACTOR, "SHEET-E", "Event sheet", "sheet", 120, 2000)
    add_item(db, ACTOR, "NAPKIN-E", "Event napkin", "napkin", 20, 300)


def venues(db: Database) -> None:
    events_venues.add_venue(
        db,
        ACTOR,
        "FEST",
        "Riverside Festival Site",
        "festival_site",
        5000,
        loading_bays=2,
        late_fee_cents_per_hour=2500,
    )
    events_venues.add_venue(db, ACTOR, "GYM1", "Northgate Gym", "gym", 800, loading_bays=1)


def festival_package(db: Database) -> None:
    events_packages.add_package(
        db,
        ACTOR,
        "FEST-PACK",
        "Festival linen",
        "festival_site,stadium",
        min_attendance=100,
        deposit_buffer_bps=1000,
    )
    events_packages.add_package_line(db, ACTOR, "FEST-PACK", "TOWEL-E", 40, 60, 200)
    events_packages.add_package_line(db, ACTOR, "FEST-PACK", "SHEET-E", 10, 150, 500)
    events_packages.add_package_line(db, ACTOR, "FEST-PACK", "NAPKIN-E", 100, 25, 50)


def seeded(db: Database) -> None:
    catalogue(db)
    venues(db)
    festival_package(db)


def draft_booking(db: Database, code: str = "EV-1") -> None:
    seeded(db)
    events_bookings.add_booking(
        db,
        ACTOR,
        code,
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "Riverside Live",
        "2027-07-10T12:00",
        "2027-07-10T23:00",
        250,
    )


def confirmed_booking(db: Database, code: str = "EV-1") -> None:
    draft_booking(db, code)
    events_deposits.hold_deposit(db, ACTOR, code, DEPOSIT_REQUIRED_CENTS, "2027-07-01", "HOLD-1")
    events_bookings.set_booking_status(db, ACTOR, code, "confirmed")


def delivered_booking(db: Database, code: str = "EV-1") -> None:
    confirmed_booking(db, code)
    events_windows.plan_window(
        db,
        ACTOR,
        "WIN-D1",
        code,
        "delivery",
        "2027-07-10T08:00",
        "2027-07-10T10:00",
        crew="crew-a",
    )
    events_windows.set_window_status(db, ACTOR, "WIN-D1", "completed", actual_at="2027-07-10T09:30")
    events_counts.record_count(
        db,
        ACTOR,
        "CNT-D1",
        code,
        "delivery",
        "2027-07-10T09:45",
        {"TOWEL-E": (100, 0, 0), "SHEET-E": (25, 0, 0), "NAPKIN-E": (240, 0, 0)},
    )
    events_bookings.set_booking_status(db, ACTOR, code, "delivered")
    events_bookings.set_booking_status(db, ACTOR, code, "in_progress", on="2027-07-10T12:00")


def collected_booking(db: Database, code: str = "EV-1") -> None:
    delivered_booking(db, code)
    events_counts.record_count(
        db,
        ACTOR,
        "CNT-C1",
        code,
        "collection",
        "2027-07-11T09:00",
        {"TOWEL-E": (92, 4, 2), "SHEET-E": (24, 1, 0), "NAPKIN-E": (230, 10, 0)},
    )
    events_windows.plan_window(
        db,
        ACTOR,
        "WIN-C1",
        code,
        "collection",
        "2027-07-11T08:00",
        "2027-07-11T10:00",
        crew="crew-b",
    )
    events_windows.set_window_status(db, ACTOR, "WIN-C1", "completed", actual_at="2027-07-11T10:40")
    events_bookings.set_booking_status(db, ACTOR, code, "collected")


def towel_profile(db: Database) -> None:
    """1000 members, 2 visits/week, 1.5 towels/visit, peak 1.5x.

    Average daily demand ceils to 429; a peak day plans 644;
    three turnaround days plus 10% safety require depth 2,126 on
    a peak day and 1,416 on an ordinary day, against par 1,000.
    """
    events_towels.add_towel_profile(
        db,
        ACTOR,
        "GYM-TOWELS",
        "GYM1",
        "TOWEL-E",
        members=1000,
        visits_per_member_week_milli=2000,
        towels_per_visit_milli=1500,
        peak_bps=15000,
        peak_days="mon,sat",
        turnaround_days=3,
        safety_bps=1000,
        par_stock=1000,
    )
