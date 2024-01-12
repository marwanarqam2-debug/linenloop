"""Shared seeding for the hospitality tests, defined once.

Every test starts from the same hotel: HTL-01 with a north site,
the NORTH plant, four items, and two room types whose par lines
make demand arithmetic hand-checkable. Subsystem seeds build on
that hotel through domain functions, never raw inserts.
"""

from __future__ import annotations

from conftest import ACTOR, Cli, make_customer, make_item, make_plant
from linenloop import (
    event_lifecycle,
    event_orders,
    event_packages,
    occupancy,
    occupancy_lifecycle,
    room_par,
    season_profiles,
    staffing_plans,
    towel_points,
    towel_programmes,
)
from linenloop.db import Database
from linenloop.sites import add_site

OTHER = "pat"


def seed_hotel(db: Database) -> None:
    make_customer(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    make_plant(db, daily_capacity_grams=500000)
    make_item(db, weight_grams=650)
    make_item(db, "TWL-B", "Bath towel", 90, 1200, category="towel", weight_grams=300)
    make_item(db, "NAP", "Napkin", 25, 300, category="napkin", weight_grams=50)
    make_item(db, "TBL", "Tablecloth", 300, 5000, category="tablecloth", weight_grams=800)
    room_par.add_room_type(db, ACTOR, "RT-STD", "HTL-01", "Standard", 100, site_code="north")
    room_par.set_room_line(db, ACTOR, "RT-STD", "SHT-Q", 2000)
    room_par.set_room_line(db, ACTOR, "RT-STD", "TWL-B", 2000)
    room_par.add_room_type(db, ACTOR, "RT-SUITE", "HTL-01", "Suite", 20, site_code="north")
    room_par.set_room_line(db, ACTOR, "RT-SUITE", "SHT-Q", 3000)
    room_par.set_room_line(db, ACTOR, "RT-SUITE", "TWL-B", 4000)


def seed_forecast(db: Database, code: str = "FC-1", publish: bool = True) -> None:
    occupancy.create_forecast(
        db,
        ACTOR,
        code,
        "HTL-01",
        "north",
        "NORTH",
        "March outlook",
        "2027-03-01",
        "2027-03-03",
        "pms_import",
        8000,
    )
    for stay_date, occupied in (("2027-03-01", 80), ("2027-03-02", 90), ("2027-03-03", 50)):
        occupancy.set_forecast_line(
            db, ACTOR, code, "RT-STD", stay_date, occupied, 20, 10, occupied + 40, 5000
        )
        occupancy.set_forecast_line(db, ACTOR, code, "RT-SUITE", stay_date, 10, 2, 1, 18, 5000)
    if publish:
        occupancy_lifecycle.publish_forecast(db, ACTOR, code)


def seed_package(db: Database, code: str = "PKG-WED") -> None:
    event_packages.create_package(
        db, ACTOR, code, "Wedding linen", "wedding", 500, 50, 300, 10000, 8000, 250
    )
    event_packages.set_package_line(db, ACTOR, code, "NAP", 1000, 40, 1000)
    event_packages.set_package_line(db, ACTOR, code, "TBL", 125, 450, 0)


def seed_event(db: Database, code: str = "EV-1", guests: int = 100) -> None:
    seed_package(db)
    event_orders.create_event(
        db,
        ACTOR,
        code,
        "HTL-01",
        "north",
        "NORTH",
        "Spring wedding",
        "wedding",
        "Ballroom",
        "2027-04-10T18:00",
        "2027-04-10T23:00",
        "2027-04-10T14:00",
        "2027-04-11T01:00",
        guests,
        package_code="PKG-WED",
    )


def confirmed_event(db: Database, code: str = "EV-1") -> None:
    seed_event(db, code)
    event_lifecycle.confirm_event(db, ACTOR, code, crew_size=3)


def seed_towel_programme(db: Database, code: str = "SPA-1") -> None:
    towel_programmes.create_programme(
        db, ACTOR, code, "HTL-01", "north", "NORTH", "Spa towels", "spa", 300, 40, 1, "2027-03-01"
    )
    towel_programmes.set_pool_item(db, ACTOR, code, "TWL-B", 200, 50)
    towel_points.add_exchange_point(
        db, ACTOR, "SPA-DESK", code, "Spa desk", "Level 1", 200, "2027-03-01"
    )
    towel_programmes.set_programme_status(db, ACTOR, code, "active")


def seed_season(db: Database, code: str = "PEAK-27") -> None:
    season_profiles.create_profile(
        db, ACTOR, code, "NORTH", "Spring peak", "peak", "2027-03-01", "2027-03-31", 12000
    )
    season_profiles.set_role_standard(
        db, ACTOR, code, "washer_operator", 100, 6000, 1, 10, 480, 2000
    )
    season_profiles.set_role_standard(db, ACTOR, code, "finisher", 80, 4000, 1, 10, 480, 1800)
    season_profiles.set_profile_status(db, ACTOR, code, "active")


def seed_plan(db: Database, code: str = "PLAN-1") -> None:
    seed_season(db)
    staffing_plans.create_plan(db, ACTOR, code, "PEAK-27", "2027-03-01", "2027-03-03", 1000, 400000)


def seed_cli_hotel(cli: Cli) -> None:
    cli.add_customer()
    cli.add_site()
    cli.ok(
        "plant",
        "add",
        "--code",
        "NORTH",
        "--name",
        "North plant",
        "--daily-capacity-grams",
        "500000",
    )
    cli.add_item(weight_grams=650)
    cli.ok(
        "item",
        "add",
        "--code",
        "TWL-B",
        "--name",
        "Bath towel",
        "--category",
        "towel",
        "--rental",
        "0.90",
        "--replacement",
        "12.00",
        "--weight-grams",
        "300",
    )
    cli.ok(
        "room",
        "add",
        "--code",
        "RT-STD",
        "--customer",
        "HTL-01",
        "--name",
        "Standard",
        "--rooms",
        "100",
        "--site",
        "north",
    )
    cli.ok("room", "line", "RT-STD", "--item", "SHT-Q", "--pieces-per-room-milli", "2000")
    cli.ok("room", "line", "RT-STD", "--item", "TWL-B", "--pieces-per-room-milli", "2000")
