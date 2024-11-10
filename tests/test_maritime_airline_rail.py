"""Airline blanket programmes/flights and rail sleeper cycles."""

from __future__ import annotations

import pytest

from linenloop import maritime_airline, maritime_cycles, maritime_flights, maritime_rail
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from maritime_seed import (
    ACTOR,
    seed_airline,
    seed_closed_cycle,
    seed_closed_flight,
    seed_rail,
)


def test_station_and_programme_guards(db: Database) -> None:
    seed_airline(db)
    station = maritime_airline.station_detail(db, "LHR-S")
    assert station["daily_capacity_pieces"] == 1000
    assert station["active_programmes"] == 1
    with pytest.raises(ConflictError, match="already has active blanket programme"):
        maritime_airline.add_blanket_programme(
            db, ACTOR, "BA-2", "BA", "LHR-S", "blanket", 100, 50, 100, 1000
        )
    with pytest.raises(ValidationError, match="exceeds par count"):
        maritime_airline.add_blanket_programme(
            db, ACTOR, "VS-BLANKET", "VS", "LHR-S", "blanket", 100, 150, 100, 1000
        )
    with pytest.raises(ValidationError, match="blanket kind"):
        maritime_airline.add_blanket_programme(
            db, ACTOR, "VS-BLANKET", "VS", "LHR-S", "towel", 100, 50, 100, 1000
        )
    listed = maritime_flights.list_airline(db, kind="programme")
    assert isinstance(listed, list)
    assert [row["code"] for row in listed] == ["BA-BLANKET"]


def test_flight_lifecycle_loss_and_charge(db: Database) -> None:
    seed_closed_flight(db)
    flight = maritime_flights.get_flight_service(db, "FL-1")
    assert flight["uplift_count"] == 200
    assert flight["return_count"] == 180
    assert flight["loss_count"] == 20
    assert flight["surplus_count"] == 0
    assert flight["charge_cents"] == 200 * 120 + 20 * 2500
    assert flight["status"] == "closed"
    assert flight["closed_on"] == "2027-06-03"
    day = maritime_flights.station_day(db, "LHR-S", "2027-06-02")
    assert day["uplift_count"] == 200
    assert day["headroom_pieces"] == 800
    assert day["loss_count"] == 20
    assert day["over_capacity"] is False


def test_flight_surplus_returns(db: Database) -> None:
    seed_airline(db)
    maritime_flights.add_flight_service(
        db,
        ACTOR,
        "FL-9",
        "BA-BLANKET",
        "BA249",
        "2027-06-02",
        "2027-06-02T09:00",
        uplift_count=100,
    )
    maritime_flights.advance_flight(db, ACTOR, "FL-9", "uplifted")
    returned = maritime_flights.advance_flight(db, ACTOR, "FL-9", "returned", return_count=130)
    assert returned["loss_count"] == 0
    assert returned["surplus_count"] == 30
    closed = maritime_flights.advance_flight(db, ACTOR, "FL-9", "closed", on="2027-06-02")
    assert closed["charge_cents"] == 100 * 120


def test_flight_capacity_and_guards(db: Database) -> None:
    seed_airline(db)
    for index in range(5):
        maritime_flights.add_flight_service(
            db,
            ACTOR,
            f"FL-{index}",
            "BA-BLANKET",
            f"BA{100 + index}",
            "2027-06-02",
            "2027-06-02T08:00",
        )
    # 5 x 200 = 1000 reserved, the station's whole daily capacity.
    with pytest.raises(ConflictError, match="already reserves 1000"):
        maritime_flights.add_flight_service(
            db,
            ACTOR,
            "FL-X",
            "BA-BLANKET",
            "BA999",
            "2027-06-02",
            "2027-06-02T12:00",
            uplift_count=1,
        )
    with pytest.raises(ValidationError, match="exceeds programme par"):
        maritime_flights.add_flight_service(
            db,
            ACTOR,
            "FL-Y",
            "BA-BLANKET",
            "BA998",
            "2027-06-03",
            "2027-06-03T12:00",
            uplift_count=501,
        )
    with pytest.raises(ValidationError, match="does not fall on service date"):
        maritime_flights.add_flight_service(
            db,
            ACTOR,
            "FL-Y",
            "BA-BLANKET",
            "BA998",
            "2027-06-03",
            "2027-06-04T12:00",
        )
    with pytest.raises(StateError, match="cannot move from planned to returned"):
        maritime_flights.advance_flight(db, ACTOR, "FL-0", "returned", return_count=1)
    maritime_flights.advance_flight(db, ACTOR, "FL-0", "uplifted")
    with pytest.raises(ValidationError, match="needs --return-count"):
        maritime_flights.advance_flight(db, ACTOR, "FL-0", "returned")
    with pytest.raises(ValidationError, match="exceeds uplift plus par"):
        maritime_flights.advance_flight(db, ACTOR, "FL-0", "returned", return_count=701)


def test_airline_status_guards(db: Database) -> None:
    seed_airline(db)
    maritime_flights.add_flight_service(
        db, ACTOR, "FL-1", "BA-BLANKET", "BA117", "2027-06-02", "2027-06-02T10:00"
    )
    with pytest.raises(ConflictError, match="open flight"):
        maritime_airline.set_airline_status(db, ACTOR, "station", "LHR-S", "closed")
    with pytest.raises(ConflictError, match="open flight"):
        maritime_airline.set_airline_status(db, ACTOR, "programme", "BA-BLANKET", "retired")
    maritime_flights.advance_flight(db, ACTOR, "FL-1", "cancelled")
    retired = maritime_airline.set_airline_status(db, ACTOR, "programme", "BA-BLANKET", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="retired"):
        maritime_flights.add_flight_service(
            db,
            ACTOR,
            "FL-2",
            "BA-BLANKET",
            "BA118",
            "2027-06-03",
            "2027-06-03T10:00",
        )


def test_rail_service_and_carriages(db: Database) -> None:
    seed_rail(db)
    detail = maritime_rail.service_detail(db, "CALEDONIAN")
    assert detail["active_carriages"] == 2
    assert detail["active_berths"] == 76
    assert detail["sets_per_cycle"] == 152
    assert detail["depot_code"] == "EUS-DEP"
    with pytest.raises(ConflictError, match="already has carriage C1"):
        maritime_rail.add_carriage(db, ACTOR, "CAR-9", "CALEDONIAN", "C1", 20)
    maritime_rail.set_rail_status(db, ACTOR, "carriage", "CAR-2", "maintenance")
    detail = maritime_rail.service_detail(db, "CALEDONIAN")
    assert detail["active_berths"] == 40
    assert detail["sets_per_cycle"] == 80
    listed = maritime_cycles.list_rail(db, kind="carriage", status="maintenance")
    assert isinstance(listed, list)
    assert [row["code"] for row in listed] == ["CAR-2"]


def test_depot_cycle_lifecycle_and_charge(db: Database) -> None:
    seed_closed_cycle(db)
    cycle = maritime_cycles.get_depot_cycle(db, "CY-1")
    assert cycle["sets_required"] == 152
    assert cycle["sets_delivered"] == 152
    assert cycle["sets_collected"] == 150
    assert cycle["shortfall_sets"] == 0
    assert cycle["lost_sets"] == 2
    assert cycle["charge_cents"] == 152 * 450 + 2 * 6000
    assert cycle["status"] == "closed"
    day = maritime_cycles.depot_day(db, "EUS-DEP", "2027-06-03")
    assert day["sets_required"] == 152
    assert day["headroom_sets"] == 348
    assert day["over_capacity"] is False


def test_depot_cycle_shortfall(db: Database) -> None:
    seed_rail(db)
    maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-1", "CALEDONIAN", "2027-06-03")
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "delivered", sets_delivered=140)
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "collected", sets_collected=140)
    closed = maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "closed", on="2027-06-04")
    assert closed["shortfall_sets"] == 12
    assert closed["lost_sets"] == 0
    assert closed["charge_cents"] == 140 * 450


def test_depot_cycle_capacity_and_guards(db: Database) -> None:
    seed_rail(db)
    maritime_rail.add_sleeper_service(
        db,
        ACTOR,
        "NIGHT-2",
        "Night Trains",
        "EUS-DEP",
        "London-Glasgow",
        2,
        1,
        450,
        6000,
    )
    maritime_rail.add_carriage(db, ACTOR, "CAR-3", "NIGHT-2", "N1", 200)
    maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-1", "CALEDONIAN", "2027-06-03")
    # NIGHT-2 needs 400 sets; 152 already reserved of 500.
    with pytest.raises(ConflictError, match="already reserves 152"):
        maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-2", "NIGHT-2", "2027-06-03")
    with pytest.raises(ConflictError, match="already holds cycle CY-1"):
        maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-3", "CALEDONIAN", "2027-06-03")
    with pytest.raises(ValidationError, match="exceed required"):
        maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "delivered", sets_delivered=153)
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "delivered", sets_delivered=100)
    with pytest.raises(ValidationError, match="exceed delivered"):
        maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "collected", sets_collected=101)
    with pytest.raises(ConflictError, match="open cycle"):
        maritime_rail.set_rail_status(db, ACTOR, "depot", "EUS-DEP", "closed")


def test_cycle_without_carriages_refuses(db: Database) -> None:
    maritime_rail.add_depot(db, ACTOR, "DEP-1", "Depot", "York", 100)
    maritime_rail.add_sleeper_service(
        db, ACTOR, "SVC-1", "Op", "DEP-1", "York-Leeds", 1, 1, 100, 1000
    )
    with pytest.raises(ConflictError, match="no active carriages"):
        maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-1", "SVC-1", "2027-06-03")
