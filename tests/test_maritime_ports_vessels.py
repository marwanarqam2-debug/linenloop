"""Ports, vessels, routes and ship programmes: creation and guards."""

from __future__ import annotations

import pytest

from linenloop import maritime_ports, maritime_routes, maritime_ship, maritime_vessels
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from maritime_seed import ACTOR, seed_ports, seed_programme, seed_vessel


def test_port_create_detail_and_list(db: Database) -> None:
    seed_ports(db)
    port = maritime_ports.get_port(db, "SOU")
    assert port["berths"] == 2
    assert port["laundry_capacity_pieces_per_day"] == 48000
    assert port["status"] == "active"
    detail = maritime_ports.list_ports(db, code="SOU")
    assert isinstance(detail, dict)
    assert detail["home_vessels"] == 0
    assert detail["live_calls"] == 0
    ports = maritime_ports.list_ports(db)
    assert isinstance(ports, list)
    assert [row["code"] for row in ports] == ["BCN", "SOU", "TINY"]
    with pytest.raises(ConflictError) as caught:
        maritime_ports.add_port(db, ACTOR, "SOU", "Again", "GB", 1, 100, 1)
    assert caught.value.code == "conflict"
    assert caught.value.exit_status == 2
    with pytest.raises(NotFoundError) as missing:
        maritime_ports.get_port(db, "NOPE")
    assert missing.value.code == "not_found"
    with pytest.raises(ValidationError, match="berths"):
        maritime_ports.add_port(db, ACTOR, "NEW", "New", "GB", 0, 100, 1)
    with pytest.raises(ValidationError, match="whole count"):
        maritime_ports.add_port(db, ACTOR, "NEW", "New", "GB", True, 100, 1)  # type: ignore[arg-type]


def test_port_close_and_reopen(db: Database) -> None:
    seed_ports(db)
    closed = maritime_ports.set_port_status(db, ACTOR, "TINY", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="already closed"):
        maritime_ports.set_port_status(db, ACTOR, "TINY", "closed")
    reopened = maritime_ports.set_port_status(db, ACTOR, "TINY", "active")
    assert reopened["status"] == "active"
    with pytest.raises(ValidationError, match="status must be one of"):
        maritime_ports.set_port_status(db, ACTOR, "TINY", "gone")


def test_vessel_create_and_class_validation(db: Database) -> None:
    seed_vessel(db)
    vessel = maritime_vessels.get_vessel(db, "AURORA")
    assert vessel["vessel_class"] == "cruise"
    assert vessel["home_port_code"] == "SOU"
    assert vessel["berths"] == 1000
    detail = maritime_vessels.vessel_detail(db, "AURORA")
    assert detail["live_voyages"] == 0
    with pytest.raises(ValidationError, match="vessel class"):
        maritime_vessels.add_vessel(db, ACTOR, "SUB1", "Sub", "submarine", "Op", "SOU", 10, 5, 1000)
    with pytest.raises(NotFoundError):
        maritime_vessels.add_vessel(db, ACTOR, "NEW1", "New", "cargo", "Op", "NOPE", 10, 5, 1000)
    maritime_ports.set_port_status(db, ACTOR, "TINY", "closed")
    with pytest.raises(StateError, match="closed"):
        maritime_vessels.add_vessel(db, ACTOR, "NEW1", "New", "cargo", "Op", "TINY", 10, 5, 1000)


def test_vessel_status_transitions(db: Database) -> None:
    seed_vessel(db)
    laid_up = maritime_vessels.set_vessel_status(db, ACTOR, "FERRY1", "laid_up")
    assert laid_up["status"] == "laid_up"
    active = maritime_vessels.set_vessel_status(db, ACTOR, "FERRY1", "active")
    assert active["status"] == "active"
    retired = maritime_vessels.set_vessel_status(db, ACTOR, "FERRY1", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="cannot move from retired"):
        maritime_vessels.set_vessel_status(db, ACTOR, "FERRY1", "active")
    fleet = maritime_routes.list_fleet(db, kind="vessel", status="active")
    assert isinstance(fleet, list)
    assert [row["code"] for row in fleet] == ["AURORA"]


def test_route_with_legs(db: Database) -> None:
    seed_vessel(db)
    route = maritime_routes.add_route(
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
    assert route["origin_port_code"] == "SOU"
    assert route["destination_port_code"] == "BCN"
    assert route["leg_count"] == 2
    assert route["total_dwell_minutes"] == 600
    assert route["complete"] is True
    legs = maritime_routes.route_legs(db, "MED")
    assert [(leg["sequence"], leg["port_code"]) for leg in legs] == [
        (1, "SOU"),
        (2, "BCN"),
    ]
    with pytest.raises(ConflictError, match="already ends"):
        maritime_routes.add_route_leg(db, ACTOR, "MED", "TINY", 60)


def test_route_leg_validation(db: Database) -> None:
    seed_vessel(db)
    with pytest.raises(ValidationError, match="first leg port"):
        maritime_routes.add_route(db, ACTOR, "BAD", "Bad", "SOU", "BCN", 100, 600, "BCN:0,SOU:0")
    with pytest.raises(ValidationError, match="origin and destination must differ"):
        maritime_routes.add_route(db, ACTOR, "LOOP", "Loop", "SOU", "SOU", 100, 600)
    route = maritime_routes.add_route(db, ACTOR, "CHAN", "Channel", "SOU", "TINY", 50, 300)
    assert route["complete"] is False
    with pytest.raises(ValidationError, match="first leg"):
        maritime_routes.add_route_leg(db, ACTOR, "CHAN", "TINY", 30)
    maritime_routes.add_route_leg(db, ACTOR, "CHAN", "SOU", 0)
    done = maritime_routes.add_route_leg(db, ACTOR, "CHAN", "TINY", 45)
    assert done["complete"] is True
    assert done["total_dwell_minutes"] == 45
    retired = maritime_routes.retire_route(db, ACTOR, "CHAN")
    assert retired["status"] == "retired"
    routes = maritime_routes.list_fleet(db, kind="route")
    assert isinstance(routes, list)
    assert {row["code"] for row in routes} == {"CHAN"}


def test_ship_programme_and_lines(db: Database) -> None:
    seed_vessel(db)
    seed_programme(db)
    detail = maritime_ship.programme_detail(db, "CRUISE-SET")
    assert detail["itemised_pieces_per_set"] == 6
    assert detail["unitemised_pieces_per_set"] == 0
    # 2x650 + 1x1200 + 2x150 + 1x400 = 3200 grams per set.
    assert detail["set_weight_grams"] == 3200
    with pytest.raises(ConflictError, match="already has active programme"):
        maritime_ship.add_ship_programme(
            db, ACTOR, "CRUISE-2", "Other", "cruise", 5, 2, 100, 1, 100, 1000
        )
    with pytest.raises(ConflictError, match="already itemises sheet"):
        maritime_ship.add_programme_line(db, ACTOR, "CRUISE-SET", "sheet", 1, 100)
    with pytest.raises(ValidationError, match="item kind"):
        maritime_ship.add_programme_line(db, ACTOR, "CRUISE-SET", "curtain", 1, 100)


def test_ship_programme_price_and_requirement(db: Database) -> None:
    seed_vessel(db)
    with pytest.raises(ValidationError, match="replacement price"):
        maritime_ship.add_ship_programme(
            db, ACTOR, "FERRY-SET", "Ferry set", "ferry", 4, 1, 300, 2, 500, 400
        )
    with pytest.raises(ValidationError, match="integer cents"):
        maritime_ship.add_ship_programme(
            db,
            ACTOR,
            "FERRY-SET",
            "Ferry set",
            "ferry",
            4,
            1,
            300,
            2,
            1.85,
            2400,  # type: ignore[arg-type]
        )
    seed_programme(db)
    requirement = maritime_ship.programme_requirement(db, "CRUISE-SET", "AURORA")
    assert requirement["berth_pieces"] == 6000
    assert requirement["crew_pieces"] == 800
    assert requirement["total_pieces"] == 6800
    assert requirement["par_pieces"] == 7200
    assert requirement["par_covers_berths"] is True
    assert requirement["par_cover_bps"] == 12000
    assert requirement["full_change_charge_cents"] == 6800 * 185
    with pytest.raises(ValidationError, match="not ferry vessel"):
        maritime_ship.programme_requirement(db, "CRUISE-SET", "FERRY1")
    listed = maritime_ship.list_ship_programmes(db, code="CRUISE-SET", vessel="AURORA")
    assert isinstance(listed, dict)
    assert listed["requirement"]["total_pieces"] == 6800


def test_ship_programme_retire_frees_class(db: Database) -> None:
    seed_vessel(db)
    seed_programme(db)
    retired = maritime_ship.set_ship_programme_status(db, ACTOR, "CRUISE-SET", "retired")
    assert retired["status"] == "retired"
    replacement = maritime_ship.add_ship_programme(
        db, ACTOR, "CRUISE-2", "Cruise set v2", "cruise", 5, 2, 1100, 1, 190, 2500
    )
    assert replacement["status"] == "active"
    with pytest.raises(StateError, match="retired"):
        maritime_ship.add_programme_line(db, ACTOR, "CRUISE-SET", "napkin", 1, 50)


def test_port_capacity_on_empty_day(db: Database) -> None:
    seed_vessel(db)
    capacity = maritime_ports.port_capacity_on(db, "SOU", "2027-06-01")
    assert capacity["capacity_pieces_per_day"] == 48000
    assert capacity["committed_pieces"] == 0
    assert capacity["headroom_pieces"] == 48000
    assert capacity["over_capacity"] is False
