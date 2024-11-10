"""Shared maritime seed: one cruise turnaround, flight and sleeper cycle.

Numbers are chosen so every derived figure is exact and stated in
the tests: turnaround TA-1 requires 950 embark sets at 6 pieces
plus 100 crew sets at 2 pieces = 5900 pieces against a prorated
capacity of 16000, and charges 5900 x 185c on completion. Flight
FL-1 uplifts 200 blankets, returns 180, loses 20 and charges
200 x 120c + 20 x 2500c. Cycle CY-1 requires 76 berths x 2 sets
= 152 sets, delivers all, collects 150 and charges
152 x 450c + 2 x 6000c.
"""

from __future__ import annotations

from linenloop import (
    maritime_airline,
    maritime_calls,
    maritime_cycles,
    maritime_flights,
    maritime_ports,
    maritime_rail,
    maritime_routes,
    maritime_ship,
    maritime_turnarounds,
    maritime_vessels,
    maritime_voyages,
)
from linenloop.db import Database

ACTOR = "sam"


def seed_ports(db: Database) -> None:
    maritime_ports.add_port(db, ACTOR, "SOU", "Southampton", "GB", 2, 48000, 4)
    maritime_ports.add_port(db, ACTOR, "BCN", "Barcelona", "ES", 3, 36000, 3)
    maritime_ports.add_port(db, ACTOR, "TINY", "Tinyhaven", "GB", 1, 2400, 1)


def seed_vessel(db: Database) -> None:
    seed_ports(db)
    maritime_vessels.add_vessel(
        db,
        ACTOR,
        "AURORA",
        "Aurora of the Seas",
        "cruise",
        "Aurora Cruises",
        "SOU",
        1000,
        400,
        100000,
    )
    maritime_vessels.add_vessel(
        db,
        ACTOR,
        "FERRY1",
        "Channel Ferry",
        "ferry",
        "Channel Lines",
        "SOU",
        200,
        50,
        30000,
    )


def seed_route_voyage_call(db: Database) -> None:
    seed_vessel(db)
    maritime_routes.add_route(
        db,
        ACTOR,
        "MED",
        "Southampton to Barcelona",
        "SOU",
        "BCN",
        1200,
        2880,
        "SOU:0,BCN:600",
    )
    maritime_voyages.add_voyage(db, ACTOR, "VOY-1", "AURORA", "MED", "2027-06-01", "2027-06-08")
    maritime_calls.add_port_call(
        db,
        ACTOR,
        "CALL-1",
        "AURORA",
        "SOU",
        "turnaround",
        "2027-06-01T06:00",
        "2027-06-01T18:00",
        passengers_disembark=900,
        passengers_embark=950,
        voyage_code="VOY-1",
    )


def seed_programme(db: Database) -> None:
    maritime_ship.add_ship_programme(
        db,
        ACTOR,
        "CRUISE-SET",
        "Cruise berth set",
        "cruise",
        6,
        2,
        1200,
        1,
        185,
        2400,
    )
    for item, pieces, weight in (
        ("sheet", 2, 650),
        ("duvet", 1, 1200),
        ("pillowcase", 2, 150),
        ("towel", 1, 400),
    ):
        maritime_ship.add_programme_line(db, ACTOR, "CRUISE-SET", item, pieces, weight)


def seed_turnaround(db: Database) -> None:
    seed_route_voyage_call(db)
    seed_programme(db)
    maritime_turnarounds.plan_turnaround(
        db,
        ACTOR,
        "TA-1",
        "CALL-1",
        "CRUISE-SET",
        "2027-06-01T07:00",
        "2027-06-01T15:00",
        900,
        950,
        100,
    )


def seed_completed_turnaround(db: Database) -> None:
    seed_turnaround(db)
    maritime_calls.set_port_call_status(db, ACTOR, "CALL-1", "confirmed")
    maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "ready")
    maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "in_progress")
    maritime_turnarounds.advance_turnaround(
        db,
        ACTOR,
        "TA-1",
        "completed",
        delivered_pieces=5900,
        collected_pieces=5400,
        on="2027-06-01",
    )


def seed_airline(db: Database) -> None:
    maritime_airline.add_station(db, ACTOR, "LHR-S", "Heathrow station", "LHR", "GB", 1000)
    maritime_airline.add_blanket_programme(
        db, ACTOR, "BA-BLANKET", "BA", "LHR-S", "blanket", 500, 200, 120, 2500
    )


def seed_closed_flight(db: Database) -> None:
    seed_airline(db)
    maritime_flights.add_flight_service(
        db, ACTOR, "FL-1", "BA-BLANKET", "BA117", "2027-06-02", "2027-06-02T10:00"
    )
    maritime_flights.advance_flight(db, ACTOR, "FL-1", "uplifted")
    maritime_flights.advance_flight(db, ACTOR, "FL-1", "returned", return_count=180)
    maritime_flights.advance_flight(db, ACTOR, "FL-1", "closed", on="2027-06-03")


def seed_rail(db: Database) -> None:
    maritime_rail.add_depot(db, ACTOR, "EUS-DEP", "Euston depot", "London", 500)
    maritime_rail.add_sleeper_service(
        db,
        ACTOR,
        "CALEDONIAN",
        "Caledonian Sleeper",
        "EUS-DEP",
        "London-Edinburgh",
        2,
        1,
        450,
        6000,
    )
    maritime_rail.add_carriage(db, ACTOR, "CAR-1", "CALEDONIAN", "C1", 40)
    maritime_rail.add_carriage(db, ACTOR, "CAR-2", "CALEDONIAN", "C2", 36)


def seed_closed_cycle(db: Database) -> None:
    seed_rail(db)
    maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-1", "CALEDONIAN", "2027-06-03")
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "delivered", sets_delivered=152)
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "collected", sets_collected=150)
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "closed", on="2027-06-04")


def seed_all_closed(db: Database) -> None:
    seed_completed_turnaround(db)
    seed_closed_flight(db)
    seed_closed_cycle(db)
