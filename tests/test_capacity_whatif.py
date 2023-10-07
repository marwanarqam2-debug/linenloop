"""Capacity what-if: whole cycles, variants, sensitivity, break-even."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop.capacity_variants import capacity_for_plant, sensitivity_table, whatif_variants
from linenloop.capacity_whatif import (
    FleetSpec,
    break_even_demand_grams,
    capacity_analysis,
    machine_throughput_grams,
    programme_cycles,
)
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.machine_calendar import set_machine_shift
from linenloop.machines import add_machine
from linenloop.plants import add_plant


def test_machine_throughput_counts_whole_cycles_only() -> None:
    # 960-minute shift, 45-minute cycles: 21 whole cycles, not 21.33.
    assert machine_throughput_grams(100000, 45, 960) == 2100000
    assert machine_throughput_grams(100000, 60, 960) == 1600000
    assert machine_throughput_grams(100000, 45, 44) == 0


def test_programme_cycles_round_up_per_programme() -> None:
    result = programme_cycles(
        {"standard": 150000, "delicate": 40000, "thermal_disinfect": 0}, 100000
    )
    rows = {row["program"]: row for row in result["programmes"]}
    assert rows["standard"]["cycles_per_day"] == 2
    assert rows["standard"]["machine_minutes_per_day"] == 90
    assert rows["delicate"]["cycles_per_day"] == 1
    assert rows["delicate"]["machine_minutes_per_day"] == 35
    assert rows["thermal_disinfect"]["cycles_per_day"] == 0
    assert result["demand_grams_per_day"] == 190000
    assert result["cycles_per_day"] == 3
    assert result["machine_minutes_per_day"] == 125
    assert result["weighted_cycle_minutes_milli"] == 41666
    with pytest.raises(ValidationError):
        programme_cycles({"bogus": 1000}, 100000)


def test_capacity_analysis_exact() -> None:
    # Demand 4.2t/day, 100kg loads, 45m cycles, 960m shifts, 2 machines.
    result = capacity_analysis(4200000, FleetSpec(100000, 45, 960, 2))
    assert result["cycles_per_day"] == 42
    assert result["machine_minutes_needed"] == 1890
    assert result["throughput_grams_per_day"] == 4200000
    assert result["utilisation_bps"] == 10000
    assert result["unmet_grams_per_day"] == 0
    assert result["headroom_grams_per_day"] == 0
    # At an 85% target, usable minutes/machine = 816; 1890/816 -> 3.
    assert result["required_machines"] == 3
    assert result["additional_machines_needed"] == 1


def test_capacity_analysis_unmet_and_zero_demand() -> None:
    result = capacity_analysis(5000000, FleetSpec(100000, 45, 960, 2))
    assert result["unmet_grams_per_day"] == 800000
    assert result["unmet_bps"] == 1600
    assert result["utilisation_bps"] == 11905
    zero = capacity_analysis(0, FleetSpec(100000, 45, 960, 2))
    assert zero["cycles_per_day"] == 0
    assert zero["required_machines"] == 0
    assert zero["unmet_bps"] == 0
    assert zero["utilisation_bps"] == 0
    with pytest.raises(ValidationError):
        capacity_analysis(1000, FleetSpec(100000, 45, 30, 1))  # shift < one cycle


def test_break_even_demand() -> None:
    # Machine costs 5000c/day; outsourcing 50c/kg: overflow of 100kg
    # costs the same, so break-even is throughput + 100kg.
    assert break_even_demand_grams(4200000, 5000, 50) == 4300000
    assert break_even_demand_grams(4200000, 5000, 0) is None
    assert break_even_demand_grams(4200000, 0, 50) == 4200000


def whatif_5t(**kwargs: int) -> dict[str, object]:
    return whatif_variants(
        5000000,
        100000,
        45,
        960,
        2,
        machine_daily_cost_cents=5000,
        shift_extension_cost_cents_per_hour=1000,
        **kwargs,
    )


def test_whatif_ranks_feasible_cheapest_first() -> None:
    # 2 machines wash 4.2t; demand 5t leaves 800kg unmet.
    result = whatif_5t(outsource_cents_per_kg=10)
    variants = {row["variant"]: row for row in result["variants"]}
    assert variants["base"]["feasible"] is False
    assert variants["base"]["unmet_grams_per_day"] == 800000
    # Outsourcing 800kg at 10c/kg = 8000c; total 10000 + 8000.
    assert variants["outsource_overflow"]["daily_cost_cents"] == 18000
    assert variants["outsource_overflow"]["feasible"] is True
    assert variants["outsource_overflow"]["unmet_grams_per_day"] == 0
    # A third machine: 15000c/day and covers everything.
    assert variants["add_1_machine"]["daily_cost_cents"] == 15000
    assert variants["add_1_machine"]["feasible"] is True
    # Extending both shifts by 2h: 2 * 2h * 1000c = 4000c extra, but
    # throughput only rises to 2 * 24 * 100kg = 4.8t: still unmet.
    assert variants["extend_shift_120m"]["throughput_grams_per_day"] == 4800000
    assert variants["extend_shift_120m"]["daily_cost_cents"] == 14000
    assert variants["extend_shift_120m"]["feasible"] is False
    assert result["recommendation"] == "add_1_machine"
    assert result["variants"][0]["variant"] == "add_1_machine"
    assert result["variants"][0]["rank"] == 1
    # Every feasible variant ranks before every infeasible one.
    feasibility = [row["feasible"] for row in result["variants"]]
    assert feasibility == sorted(feasibility, reverse=True)
    assert result["break_even_demand_grams"] == 4200000 + 500000


def test_whatif_service_constraint_can_allow_unmet() -> None:
    result = whatif_5t(max_unmet_bps=2000)
    # Base leaves 16% unmet, inside a 20% ceiling, and is cheapest.
    assert result["recommendation"] == "base"


def test_whatif_no_feasible_variant_recommends_nothing() -> None:
    result = whatif_variants(50000000, 100000, 45, 960, 2)
    assert result["recommendation"] is None
    assert all(not row["feasible"] for row in result["variants"])


def test_sensitivity_table_spans_minus_30_to_plus_50() -> None:
    rows = sensitivity_table(4000000, FleetSpec(100000, 45, 960, 2))
    assert [row["factor_bps"] for row in rows] == [
        7000,
        8000,
        9000,
        10000,
        11000,
        12000,
        13000,
        14000,
        15000,
    ]
    assert rows[0]["demand_grams_per_day"] == 2800000
    assert rows[3]["demand_grams_per_day"] == 4000000
    assert rows[-1]["demand_grams_per_day"] == 6000000
    assert rows[-1]["unmet_grams_per_day"] == 1800000
    required = [row["required_machines"] for row in rows]
    assert required == sorted(required)


def test_capacity_for_plant_uses_registered_fleet(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", daily_capacity_grams=5000000)
    add_machine(db, ACTOR, "W-1", "NORTH", "Washer 1", "washer", 100000)
    add_machine(db, ACTOR, "W-2", "NORTH", "Washer 2", "washer", 100000)
    set_machine_shift(db, ACTOR, "W-1", "mon,tue,wed,thu,fri", "06:00", "22:00")
    set_machine_shift(db, ACTOR, "W-2", "mon,tue,wed,thu,fri", "06:00", "22:00")
    result = capacity_for_plant(
        db,
        "NORTH",
        5000000,
        "standard",
        machine_monthly_cost_cents=130000,
        outsource_cents_per_kg=10,
        shift_extension_cost_cents_per_hour=1000,
    )
    assert result["plant_code"] == "NORTH"
    assert result["fleet_machines"] == 2
    assert result["shift_minutes"] == 960
    assert result["exact_fleet_throughput_grams_per_day"] == 4200000
    assert result["base"]["unmet_grams_per_day"] == 800000
    assert result["recommendation"] == "add_1_machine"
    assert len(result["sensitivity"]) == 9
    with pytest.raises(ValidationError):
        capacity_for_plant(db, "NORTH", 1000, "thermal_disinfect")
