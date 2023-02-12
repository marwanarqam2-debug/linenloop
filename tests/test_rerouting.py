"""Route exceptions, reroute planning/applying and stop transfers."""

from __future__ import annotations

import pytest

from linenloop import rerouting
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.inventory import receive_stock
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.route_execution import complete_stop, dispatch_route
from linenloop.routes import add_stop, create_route, list_stops
from linenloop.sites import add_site
from linenloop.vehicles import add_vehicle

ACTOR = "sam"
DAY = "2027-02-01"  # a Monday


@pytest.fixture()
def seeded(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", latitude=51.5, longitude=-0.12)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    # Stops due north of the depot: 1112 milli-km per 0.01 degree.
    add_site(db, ACTOR, "HTL-01", "near", "Near", latitude=51.51, longitude=-0.12)
    add_site(
        db,
        ACTOR,
        "HTL-01",
        "mid",
        "Mid",
        window_start="07:00",
        window_end="08:15",
        latitude=51.52,
        longitude=-0.12,
    )
    add_site(db, ACTOR, "HTL-01", "far", "Far", latitude=51.53, longitude=-0.12)
    add_site(db, ACTOR, "HTL-01", "lost", "No coordinates")
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    receive_stock(db, ACTOR, "SHT-Q", 1000, plant_code="NORTH")
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", capacity_grams=800000, capacity_pieces=2000)
    add_vehicle(db, ACTOR, "VAN-2", "Small van", capacity_grams=50000, capacity_pieces=50)


def make_delivery(db: Database, code: str, site: str, quantity: int = 10) -> None:
    contract = f"C-{code}"
    add_contract(db, ACTOR, contract, "HTL-01", "2027-01-01", site_code=site, plant_code="NORTH")
    set_contract_line(db, ACTOR, contract, "SHT-Q", 500)
    set_contract_status(db, ACTOR, contract, "active")
    plan_delivery(db, ACTOR, code, contract, DAY)
    add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", quantity)


def make_route(db: Database, code: str = "R-1", vehicle: str = "VAN-1") -> None:
    create_route(
        db,
        ACTOR,
        code,
        "Monday north",
        DAY,
        vehicle,
        driver="Jo",
        depot_latitude=51.5,
        depot_longitude=-0.12,
    )


def test_exception_lifecycle(db: Database, seeded: None) -> None:
    make_route(db)
    row = rerouting.report_exception(
        db, ACTOR, "X-1", "R-1", "road_closure", "2027-02-01T08:20", "bridge shut"
    )
    assert row["status"] == "open"
    assert row["route_code"] == "R-1"
    with pytest.raises(ConflictError):
        rerouting.report_exception(db, ACTOR, "X-1", "R-1", "late_running", "2027-02-01T08:30")
    assert [e["code"] for e in rerouting.list_exceptions(db, status="open")] == ["X-1"]
    resolved = rerouting.resolve_exception(
        db, ACTOR, "X-1", "diverted via ring road", "2027-02-01T09:00"
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"] == "2027-02-01T09:00"
    with pytest.raises(StateError):
        rerouting.resolve_exception(db, ACTOR, "X-1")
    with pytest.raises(ValidationError):
        rerouting.report_exception(db, ACTOR, "X-2", "R-1", "alien_invasion", "2027-02-01T09:00")


def test_plan_reroute_nearest_neighbour_and_window(db: Database, seeded: None) -> None:
    for code, site in [("D-FAR", "far"), ("D-MID", "mid"), ("D-NEAR", "near")]:
        make_delivery(db, code, site)
    make_route(db)
    for code in ["D-FAR", "D-MID", "D-NEAR"]:
        add_stop(db, ACTOR, "R-1", code)
    plan = rerouting.plan_reroute(db, "R-1", depart_at="2027-02-01T08:00")
    assert plan["start_source"] == "depot"
    assert plan["ordered_delivery_codes"] == ["D-NEAR", "D-MID", "D-FAR"]
    assert plan["planned_km_milli"] == 3336
    assert plan["original_km_milli"] == 5560
    assert plan["added_km_milli"] == -2224
    assert plan["added_minutes"] == -5
    stops = {stop["delivery_code"]: stop for stop in plan["stops"]}
    # 1112 milli-km at 30 km/h rounds up to 3 minutes; 10 service each.
    assert stops["D-NEAR"]["eta"] == "2027-02-01T08:03"
    assert stops["D-MID"]["eta"] == "2027-02-01T08:16"
    assert stops["D-FAR"]["eta"] == "2027-02-01T08:29"
    assert stops["D-MID"]["misses_window"] is True
    assert plan["window_misses"] == ["D-MID"]
    assert plan["unplaced"] == []


def test_plan_reroute_unplaced_and_exception_departure(db: Database, seeded: None) -> None:
    make_delivery(db, "D-NEAR", "near")
    make_delivery(db, "D-LOST", "lost")
    make_route(db)
    add_stop(db, ACTOR, "R-1", "D-LOST")
    add_stop(db, ACTOR, "R-1", "D-NEAR")
    rerouting.report_exception(db, ACTOR, "X-1", "R-1", "vehicle_breakdown", "2027-02-01T10:30")
    plan = rerouting.plan_reroute(db, "R-1", exception_code="X-1")
    assert plan["exception_kind"] == "vehicle_breakdown"
    assert plan["depart_at"] == "2027-02-01T10:30"
    assert plan["ordered_delivery_codes"] == ["D-NEAR", "D-LOST"]
    assert plan["unplaced"] == ["D-LOST"]
    assert plan["stops"][1]["placed"] is False
    assert plan["stops"][1]["eta"] is None
    make_route(db, "R-2", "VAN-2")
    with pytest.raises(ValidationError):  # exception belongs to R-1
        rerouting.plan_reroute(db, "R-2", exception_code="X-1")


def test_apply_reroute_planned_route(db: Database, seeded: None) -> None:
    for code, site in [("D-FAR", "far"), ("D-NEAR", "near")]:
        make_delivery(db, code, site)
    make_route(db)
    add_stop(db, ACTOR, "R-1", "D-FAR")
    add_stop(db, ACTOR, "R-1", "D-NEAR")
    with pytest.raises(ValidationError):  # must name exactly the pending stops
        rerouting.apply_reroute(db, ACTOR, "R-1", ["D-NEAR"], "road closure")
    rerouting.apply_reroute(db, ACTOR, "R-1", ["D-NEAR", "D-FAR"], "road closure")
    assert [s["delivery_code"] for s in list_stops(db, "R-1")] == ["D-NEAR", "D-FAR"]
    assert [s["sequence"] for s in list_stops(db, "R-1")] == [1, 2]


def test_apply_reroute_mid_route_keeps_completed_history(db: Database, seeded: None) -> None:
    for code, site in [("D-NEAR", "near"), ("D-FAR", "far"), ("D-MID", "mid")]:
        make_delivery(db, code, site)
        pick_delivery(db, ACTOR, code)
    make_route(db)
    for code in ["D-NEAR", "D-FAR", "D-MID"]:
        add_stop(db, ACTOR, "R-1", code)
    dispatch_route(db, ACTOR, "R-1")
    dispatch_delivery(db, ACTOR, "D-NEAR")
    complete_delivery(db, ACTOR, "D-NEAR")
    complete_stop(db, ACTOR, "R-1", "D-NEAR")
    rerouting.apply_reroute(db, ACTOR, "R-1", ["D-MID", "D-FAR"], "site_closed at far")
    stops = list_stops(db, "R-1")
    assert [(s["delivery_code"], s["sequence"], s["status"]) for s in stops] == [
        ("D-NEAR", 1, "completed"),
        ("D-MID", 2, "pending"),
        ("D-FAR", 3, "pending"),
    ]


def test_move_stop_capacity_and_transfer(db: Database, seeded: None) -> None:
    make_delivery(db, "D-BIG", "near", quantity=100)  # 65,000g
    make_delivery(db, "D-SMALL", "mid", quantity=10)
    make_route(db, "R-1", "VAN-1")
    add_stop(db, ACTOR, "R-1", "D-BIG")
    add_stop(db, ACTOR, "R-1", "D-SMALL")
    make_route(db, "R-2", "VAN-2")  # 50,000g / 50 pieces
    with pytest.raises(ConflictError):
        rerouting.move_stop(db, ACTOR, "D-BIG", "R-1", "R-2")
    moved = rerouting.move_stop(db, ACTOR, "D-SMALL", "R-1", "R-2")
    assert moved["code"] == "R-2"
    assert [s["delivery_code"] for s in list_stops(db, "R-1")] == ["D-BIG"]
    assert [(s["delivery_code"], s["sequence"]) for s in list_stops(db, "R-2")] == [("D-SMALL", 1)]
    with pytest.raises(NotFoundError):
        rerouting.move_stop(db, ACTOR, "D-SMALL", "R-1", "R-2")
    with pytest.raises(ValidationError):
        rerouting.move_stop(db, ACTOR, "D-BIG", "R-1", "R-1")
