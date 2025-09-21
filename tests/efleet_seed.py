"""Seed shapes for the electric-fleet round: depot, vans, tariffs."""

from __future__ import annotations

from conftest import ACTOR, make_plant
from linenloop import efleet_charging, efleet_registry, efleet_tariffs, routes, vehicles
from linenloop.db import Database


def efleet_world(db: Database) -> None:
    """NORTH depot, VAN-1/VAN-2, EV-1 (ccs) / EV-2 (chademo), chargers.

    EV-1: 60 kWh nameplate, 54 kWh usable, 270 Wh/km, 50 kW max.
    CH-1: ccs 50 kW with a 60 kW depot peak cap. CH-2: type2 22 kW.
    NIGHT tariff 22:00-06:00 at 12c/kWh, 200 g/kWh; DAY 06:00-22:00
    at 30c/kWh, 450 g/kWh. RT-1 is a planned route on VAN-1.
    """
    make_plant(db)
    vehicles.add_vehicle(db, ACTOR, "VAN-1", "Van one", 800_000, 400)
    vehicles.add_vehicle(db, ACTOR, "VAN-2", "Van two", 800_000, 400)
    efleet_registry.add_ev(
        db,
        ACTOR,
        "EV-1",
        "VAN-1",
        "Electric van one",
        "ccs",
        60_000,
        54_000,
        200_000,
        270,
        50_000,
        in_service_on="2027-01-01",
    )
    efleet_registry.set_ev_status(db, ACTOR, "EV-1", "active")
    efleet_registry.add_ev(
        db,
        ACTOR,
        "EV-2",
        "VAN-2",
        "Electric van two",
        "chademo",
        40_000,
        36_000,
        140_000,
        250,
        40_000,
    )
    efleet_registry.set_ev_status(db, ACTOR, "EV-2", "active")
    efleet_registry.add_charger(
        db,
        ACTOR,
        "CH-1",
        "NORTH",
        "Depot fast charger",
        "ccs",
        50_000,
        bays=2,
        peak_cap_w=60_000,
    )
    efleet_registry.set_charger_status(db, ACTOR, "CH-1", "active")
    efleet_registry.add_charger(
        db,
        ACTOR,
        "CH-2",
        "NORTH",
        "Depot slow charger",
        "type2",
        22_000,
    )
    efleet_registry.set_charger_status(db, ACTOR, "CH-2", "active")
    efleet_tariffs.add_tariff(
        db, ACTOR, "NIGHT", "Night rate", "22:00", "06:00", 12, 200, "2027-01-01"
    )
    efleet_tariffs.set_tariff_status(db, ACTOR, "NIGHT", "active")
    efleet_tariffs.add_tariff(db, ACTOR, "DAY", "Day rate", "06:00", "22:00", 30, 450, "2027-01-01")
    efleet_tariffs.set_tariff_status(db, ACTOR, "DAY", "active")
    routes.create_route(db, ACTOR, "RT-1", "North round", "2027-06-02", "VAN-1")


def night_session(db: Database, code: str = "SES-1") -> None:
    """27 kWh overnight on CH-1: 324c, 5400 g at the night tariff."""
    efleet_charging.record_session(
        db,
        ACTOR,
        code,
        "EV-1",
        "CH-1",
        "2027-06-01T23:00",
        "2027-06-02T00:00",
        100_000,
        127_000,
        2000,
        7000,
    )
