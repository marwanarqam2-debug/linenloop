import pytest

from conftest import Cli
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
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import move_stock, receive_stock
from linenloop.items import add_item
from linenloop.route_execution import (
    complete_route,
    complete_stop,
    dispatch_route,
    route_load,
)
from linenloop.routes import (
    add_stop,
    create_route,
    list_stops,
    remove_stop,
    reorder_stops,
)
from linenloop.sites import add_site
from linenloop.vehicles import add_vehicle, set_vehicle_status


def make_delivery(
    db: Database,
    code: str,
    customer: str,
    deliver: int,
    collect: int,
    site: str | None = None,
) -> None:
    add_contract(db, "sam", f"C-{code}", customer, "2027-01-01", site_code=site)
    set_contract_line(db, "sam", f"C-{code}", "SHT-Q", 500)
    set_contract_status(db, "sam", f"C-{code}", "active")
    plan_delivery(db, "sam", code, f"C-{code}", "2027-02-01")
    if deliver:
        add_delivery_line(db, "sam", code, "SHT-Q", "deliver", deliver)
    if collect:
        add_delivery_line(db, "sam", code, "SHT-Q", "collect", collect)


@pytest.fixture()
def seeded(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    add_customer(db, "sam", "HTL-02", "Airport Hotel", "hotel")
    add_site(db, "sam", "HTL-01", "north", "North", latitude=51.51, longitude=-0.12)
    add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    receive_stock(db, "sam", "SHT-Q", 1000)
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 300, customer_code="HTL-01")
    move_stock(db, "sam", "SHT-Q", "plant", "customer", 300, customer_code="HTL-02")
    add_vehicle(db, "sam", "VAN-1", "Sprinter", capacity_grams=100_000, capacity_pieces=150)


def test_route_stops_ordering(db: Database, seeded: None) -> None:
    make_delivery(db, "D-1", "HTL-01", 50, 40)
    make_delivery(db, "D-2", "HTL-02", 60, 55)
    make_delivery(db, "D-3", "HTL-01", 10, 10)
    create_route(db, "sam", "R-1", "Monday north", "2027-02-01", "VAN-1", driver="Jo")
    add_stop(db, "sam", "R-1", "D-1")
    add_stop(db, "sam", "R-1", "D-3")
    add_stop(db, "sam", "R-1", "D-2", sequence=2)
    assert [s["delivery_code"] for s in list_stops(db, "R-1")] == ["D-1", "D-2", "D-3"]
    reorder_stops(db, "sam", "R-1", ["D-3", "D-2", "D-1"])
    assert [s["sequence"] for s in list_stops(db, "R-1")] == [1, 2, 3]
    remove_stop(db, "sam", "R-1", "D-2")
    assert [s["delivery_code"] for s in list_stops(db, "R-1")] == ["D-3", "D-1"]
    with pytest.raises(ValidationError):
        reorder_stops(db, "sam", "R-1", ["D-3"])
    with pytest.raises(ConflictError):
        add_stop(db, "sam", "R-1", "D-3")


def test_stop_must_match_route_day(db: Database, seeded: None) -> None:
    make_delivery(db, "D-1", "HTL-01", 50, 40)
    create_route(db, "sam", "R-2", "Tuesday", "2027-02-02", "VAN-1")
    with pytest.raises(ValidationError):
        add_stop(db, "sam", "R-2", "D-1")


def test_load_simulation_and_capacity_dispatch_block(db: Database, seeded: None) -> None:
    make_delivery(db, "D-1", "HTL-01", 100, 140)
    make_delivery(db, "D-2", "HTL-02", 40, 0)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    add_stop(db, "sam", "R-1", "D-1")
    add_stop(db, "sam", "R-1", "D-2")
    load = route_load(db, "R-1")
    # Leaves with 140 pieces; after D-1 it carries 40 clean + 140 soiled.
    assert load["peak_pieces"] == 180
    assert load["over_capacity"] is True
    pick_delivery(db, "sam", "D-1")
    pick_delivery(db, "sam", "D-2")
    with pytest.raises(ConflictError):
        dispatch_route(db, "sam", "R-1")


def test_dispatch_complete_flow(db: Database, seeded: None) -> None:
    make_delivery(db, "D-1", "HTL-01", 50, 40)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    add_stop(db, "sam", "R-1", "D-1")
    with pytest.raises(StateError):
        dispatch_route(db, "sam", "R-1")  # not picked yet
    pick_delivery(db, "sam", "D-1")
    assert dispatch_route(db, "sam", "R-1")["status"] == "dispatched"
    with pytest.raises(StateError):
        complete_stop(db, "sam", "R-1", "D-1")  # delivery not completed
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1")
    complete_stop(db, "sam", "R-1", "D-1")
    assert complete_route(db, "sam", "R-1")["status"] == "completed"


def test_vehicle_with_open_route_cannot_leave_service(db: Database, seeded: None) -> None:
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    with pytest.raises(ConflictError):
        set_vehicle_status(db, "sam", "VAN-1", "maintenance")


def test_optimise_route_orders_by_nearest_neighbour(db: Database, seeded: None) -> None:
    from linenloop.route_planning import haversine_km, optimise_route

    # HTL-01/north sits at (51.51, -0.12); put HTL-02/east further east
    # and add the stops far-first so optimisation has work to do.
    add_site(db, "sam", "HTL-02", "east", "East", latitude=51.50, longitude=-0.05)
    make_delivery(db, "D-FAR", "HTL-02", 10, 0, site="east")
    make_delivery(db, "D-NEAR", "HTL-01", 10, 0, site="north")
    create_route(
        db,
        "sam",
        "R-OPT",
        "Optimised",
        "2027-02-01",
        "VAN-1",
        depot_latitude=51.50,
        depot_longitude=-0.14,
    )
    add_stop(db, "sam", "R-OPT", "D-FAR")
    add_stop(db, "sam", "R-OPT", "D-NEAR")
    preview = optimise_route(db, "sam", "R-OPT", apply=False)
    assert preview["order"] == ["D-NEAR", "D-FAR"]
    assert [s["delivery_code"] for s in list_stops(db, "R-OPT")] == ["D-FAR", "D-NEAR"]
    applied = optimise_route(db, "sam", "R-OPT")
    assert applied["applied"] is True
    assert [s["delivery_code"] for s in list_stops(db, "R-OPT")] == ["D-NEAR", "D-FAR"]
    assert applied["total_distance_km"] > 0
    assert haversine_km(51.5, -0.12, 51.5, -0.12) == 0.0


def test_optimise_refuses_missing_coordinates(db: Database, seeded: None) -> None:
    from linenloop.route_planning import optimise_route

    make_delivery(db, "D-1", "HTL-01", 10, 0)
    make_delivery(db, "D-2", "HTL-02", 10, 0)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    add_stop(db, "sam", "R-1", "D-1")
    add_stop(db, "sam", "R-1", "D-2")
    with pytest.raises(ValidationError):
        optimise_route(db, "sam", "R-1")


def test_vehicle_and_route_cli_round_trip(cli: Cli) -> None:
    assert (
        cli(
            "vehicle",
            "add",
            "--code",
            "VAN-1",
            "--name",
            "Sprinter",
            "--capacity-grams",
            "800000",
            "--capacity-pieces",
            "2000",
        )
        == 0
    )
    assert cli("vehicle", "list") == 0
    assert (
        cli(
            "route",
            "create",
            "--code",
            "R-1",
            "--name",
            "Monday",
            "--on",
            "2027-02-01",
            "--vehicle",
            "VAN-1",
            "--driver",
            "Jo",
        )
        == 0
    )
    assert cli("route", "show", "R-1") == 0
    assert cli("route", "load", "R-1") == 0
    assert cli("route", "cancel", "R-1") == 0
    assert cli("vehicle", "maintenance", "VAN-1") == 0
    assert cli("vehicle", "activate", "VAN-1") == 0


def test_skip_stop_and_complete_route_rules(db: Database, seeded: None) -> None:
    from linenloop.route_execution import cancel_route

    make_delivery(db, "D-1", "HTL-01", 50, 40)
    make_delivery(db, "D-2", "HTL-02", 20, 10)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    add_stop(db, "sam", "R-1", "D-1")
    add_stop(db, "sam", "R-1", "D-2")
    pick_delivery(db, "sam", "D-1")
    pick_delivery(db, "sam", "D-2")
    dispatch_route(db, "sam", "R-1")
    with pytest.raises(StateError):
        complete_route(db, "sam", "R-1")
    with pytest.raises(ValidationError):
        complete_stop(db, "sam", "R-1", "D-2", skipped=True)
    complete_stop(db, "sam", "R-1", "D-2", skipped=True, notes="site closed")
    dispatch_delivery(db, "sam", "D-1")
    complete_delivery(db, "sam", "D-1")
    complete_stop(db, "sam", "R-1", "D-1")
    assert complete_route(db, "sam", "R-1")["status"] == "completed"
    with pytest.raises(StateError):
        cancel_route(db, "sam", "R-1")


def test_route_creation_validation(db: Database, seeded: None) -> None:
    from linenloop.errors import NotFoundError
    from linenloop.routes import get_route, list_routes

    with pytest.raises(NotFoundError):
        create_route(db, "sam", "R-X", "X", "2027-02-01", "VAN-99")
    with pytest.raises(ValidationError):
        create_route(db, "sam", "R-X", "X", "2027-02-01", "VAN-1", depot_latitude=51.5)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    with pytest.raises(ConflictError):
        create_route(db, "sam", "R-1", "Again", "2027-02-01", "VAN-1")
    assert [r["code"] for r in list_routes(db, scheduled_on="2027-02-01")] == ["R-1"]
    assert get_route(db, "R-1")["stops"] == 0
    with pytest.raises(StateError):
        dispatch_route(db, "sam", "R-1")  # no stops
