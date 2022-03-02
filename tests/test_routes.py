import pytest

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


def make_delivery(db: Database, code: str, customer: str, deliver: int, collect: int) -> None:
    add_contract(db, "sam", f"C-{code}", customer, "2027-01-01")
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
