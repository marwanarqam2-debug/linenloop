"""Exact energy/cost arithmetic: one rounding, half away from zero."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from efleet_seed import efleet_world, night_session
from linenloop import efleet_carbon, efleet_charging
from linenloop.db import Database
from linenloop.efleet_common import (
    carbon_grams,
    charge_minutes,
    energy_cost_cents,
    night_minutes,
    soc_needed_wh,
)
from linenloop.errors import ValidationError


def test_cost_and_carbon_round_once_half_away() -> None:
    # 27 kWh at 12c/kWh is exactly 324c; at 200 g/kWh, 5400 g.
    assert energy_cost_cents(27_000, 12) == 324
    assert carbon_grams(27_000, 200) == 5400
    # Half-cent boundary rounds away from zero, not to even:
    # 500 Wh at 1c/kWh = 0.5c -> 1c; 1500 Wh -> 1.5c -> 2c.
    assert energy_cost_cents(500, 1) == 1
    assert energy_cost_cents(1500, 1) == 2
    assert energy_cost_cents(1499, 1) == 1
    # 1 Wh at 450 g/kWh = 0.45 g -> 0; 2 Wh = 0.9 g -> 1.
    assert carbon_grams(1, 450) == 0
    assert carbon_grams(2, 450) == 1


def test_soc_and_minutes_use_ceiling() -> None:
    # 60% of 54 kWh usable is exactly 32.4 kWh.
    assert soc_needed_wh(54_000, 2000, 8000) == 32_400
    # A fractional watt-hour rounds up: 1 bp of 54 kWh is 5.4 Wh.
    assert soc_needed_wh(54_000, 0, 1) == 6
    # 32.4 kWh at 50 kW is 38.88 minutes -> 39 whole minutes.
    assert charge_minutes(32_400, 50_000) == 39
    assert charge_minutes(50_000, 50_000) == 60


def test_route_energy_exact() -> None:
    # 120 km at 270 Wh/km is 32.4 kWh exactly.
    assert efleet_carbon.route_energy_wh(120_000, 270) == 32_400
    # 1 m at 270 Wh/km is 0.27 Wh -> 0; 2 m is 0.54 -> 1.
    assert efleet_carbon.route_energy_wh(1, 270) == 0
    assert efleet_carbon.route_energy_wh(2, 270) == 1


def test_night_minutes_wrap() -> None:
    from datetime import datetime

    assert night_minutes(datetime(2027, 6, 2, 20), datetime(2027, 6, 3, 8)) == 480
    assert night_minutes(datetime(2027, 6, 2, 6), datetime(2027, 6, 2, 14)) == 0
    assert night_minutes(datetime(2027, 6, 2, 21), datetime(2027, 6, 2, 23)) == 60


def test_session_cost_reconciles(db: Database) -> None:
    efleet_world(db)
    night_session(db)
    session = efleet_charging.get_session(db, "SES-1")
    assert session["energy_wh"] == 27_000
    assert session["cost_cents"] == 324
    assert session["carbon_g"] == 5400
    report = efleet_charging.charging_report(db, "2027-06-01", "2027-06-30")
    assert report["energy_wh"] == 27_000
    assert report["cost_cents"] == 324
    assert report["avg_cents_per_kwh"] == 12
    assert report["by_charger"][0]["charger_code"] == "CH-1"


def test_quote_prices_at_tariff_in_force(db: Database) -> None:
    efleet_world(db)
    night = efleet_charging.quote_charge(db, "EV-1", "CH-1", 27_000, "2027-06-01T23:30")
    assert night["tariff_code"] == "NIGHT"
    assert night["cost_cents"] == 324
    assert night["minutes_needed"] == 33
    day = efleet_charging.quote_charge(db, "EV-1", "CH-1", 27_000, "2027-06-02T10:00")
    assert day["tariff_code"] == "DAY"
    assert day["cost_cents"] == 810
    assert day["carbon_g"] == 12_150


def test_strict_int_boundaries(db: Database) -> None:
    efleet_world(db)
    with pytest.raises(ValidationError, match="whole watt-hours"):
        efleet_charging.quote_charge(db, "EV-1", "CH-1", True, "2027-06-01T23:30")  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="whole watt-hours"):
        efleet_charging.record_session(
            db,
            ACTOR,
            "SES-9",
            "EV-1",
            "CH-1",
            "2027-06-01T23:00",
            "2027-06-02T00:00",
            0,
            27_000.0,
            2000,
            7000,  # type: ignore[arg-type]
        )
