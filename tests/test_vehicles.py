import pytest

from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.vehicles import (
    add_vehicle,
    get_vehicle,
    list_vehicles,
    require_active_vehicle,
    set_vehicle_status,
)


def test_add_and_list_vehicles(db: Database) -> None:
    vehicle = add_vehicle(db, "sam", "VAN-1", "Sprinter", 800_000, 2000, "REG-123")
    assert vehicle["capacity_grams"] == 800_000
    assert get_vehicle(db, "VAN-1")["registration"] == "REG-123"
    assert [v["code"] for v in list_vehicles(db, status="active")] == ["VAN-1"]
    with pytest.raises(ConflictError):
        add_vehicle(db, "sam", "VAN-1", "Other", 1, 1)


def test_capacity_must_be_positive(db: Database) -> None:
    with pytest.raises(ValidationError):
        add_vehicle(db, "sam", "VAN-1", "Sprinter", 0, 2000)
    with pytest.raises(ValidationError):
        add_vehicle(db, "sam", "VAN-1", "Sprinter", 800_000, 0)


def test_vehicle_status_lifecycle(db: Database) -> None:
    add_vehicle(db, "sam", "VAN-1", "Sprinter", 800_000, 2000)
    assert set_vehicle_status(db, "sam", "VAN-1", "maintenance")["status"] == "maintenance"
    with pytest.raises(StateError):
        require_active_vehicle(db, "VAN-1")
    assert set_vehicle_status(db, "sam", "VAN-1", "active")["status"] == "active"
    set_vehicle_status(db, "sam", "VAN-1", "retired")
    with pytest.raises(StateError):
        set_vehicle_status(db, "sam", "VAN-1", "active")
