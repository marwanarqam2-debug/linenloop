"""Heat recovery and water reuse: exact balances, payback, quality."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import heat_math
from linenloop import heat_recovery as hr
from linenloop import water_economics as we
from linenloop import water_reuse as wr
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def test_heat_milli_kwh_exact() -> None:
    # 10,000 L across 30.0 C: 10000*300*4186/36000 = 348,833.3 milli-kWh.
    assert heat_math.heat_milli_kwh(10000, 300) == 348833
    assert heat_math.heat_milli_kwh(1000, 10) == 1163  # 1 m3 by 1 C ~ 1.163 kWh
    assert heat_math.heat_milli_kwh(0, 300) == 0


def test_heat_balance_limiting_side() -> None:
    balance = heat_math.heat_balance(10000, 8000, 600, 150, 7000)
    assert balance["max_milli_kwh"] == 418600  # cold side limits: 8000L x 45C
    assert balance["recovered_milli_kwh"] == 293020
    assert balance["hot_out_deci_c"] == 348 and balance["cold_out_deci_c"] == 465
    assert balance["approach_deci_c"] == 135  # hot-in 600 vs cold-out 465


def test_heat_balance_fouling_derate() -> None:
    clean = heat_math.heat_balance(8000, 8000, 600, 150, 8000, 0)
    fouled = heat_math.heat_balance(8000, 8000, 600, 150, 8000, 2500)
    assert fouled["effective_bps"] == 6000
    assert fouled["recovered_milli_kwh"] == clean["recovered_milli_kwh"] * 3 // 4


@pytest.mark.parametrize(
    "args",
    [
        (0, 8000, 600, 150, 7000),
        (10000, 8000, 150, 600, 7000),
        (10000, 8000, 600, 150, 10001),
        (10000, 8000, 600, 150, -1),
    ],
)
def test_heat_balance_rejects(args: tuple[int, ...]) -> None:
    with pytest.raises(ValidationError):
        heat_math.heat_balance(*args)  # type: ignore[arg-type]


def test_effectiveness_from_ntu() -> None:
    assert heat_math.effectiveness_from_ntu(0, 5000) == 0
    assert heat_math.effectiveness_from_ntu(1000, 5000) == 5647
    assert heat_math.effectiveness_from_ntu(2000, 10000) == 6667  # balanced: NTU/(1+NTU)
    assert heat_math.effectiveness_from_ntu(5000, 0) > 9900
    with pytest.raises(ValidationError):
        heat_math.effectiveness_from_ntu(-1, 0)


def test_payback_and_npv() -> None:
    assert heat_math.payback_months(1200000, 600513) == 24
    assert heat_math.payback_months(100000, 0) is None
    assert heat_math.payback_months(100000, -5) is None
    assert heat_math.payback_months(0, 1000) == 0
    assert heat_math.npv_cents(0, 100000, 1, 0) == 100000
    assert heat_math.npv_cents(100000, 100000, 2, 1000) == 73554  # 90909+82645-100000
    assert heat_math.npv_cents(1200000, 600513, 15, 800) == 3940078


def make_exchanger(db: Database) -> None:
    make_plant(db)
    hr.add_exchanger(
        db,
        ACTOR,
        "HX-1",
        "Plate",
        effectiveness_bps=7000,
        capex_cents=1200000,
        annual_opex_cents=20000,
        plant_code="NORTH",
    )


def test_assess_recovery_exact(db: Database) -> None:
    make_exchanger(db)
    run = hr.assess_recovery(db, ACTOR, "HR-1", "HX-1", 10000, 8000, 600, 150)
    assert run["recovered_milli_kwh"] == 87906000  # 293,020/day x 300 days
    assert run["max_milli_kwh"] == 125580000
    assert run["fuel_saved_milli_kwh"] == 103418824  # grossed up at 85% boiler
    assert run["annual_saving_cents"] == 600513
    assert run["payback_months"] == 24 and run["npv_cents"] == 3940078
    assert run["exchanger_code"] == "HX-1"
    assert len(hr.list_recovery_runs(db)) == 1


def test_assess_never_pays_back(db: Database) -> None:
    hr.add_exchanger(db, ACTOR, "HX-9", "Gold plated", capex_cents=10**9, annual_opex_cents=10**7)
    run = hr.assess_recovery(db, ACTOR, "HR-9", "HX-9", 1000, 1000, 400, 200)
    assert run["payback_months"] is None and run["annual_saving_cents"] < 0


def test_exchanger_lifecycle(db: Database) -> None:
    make_exchanger(db)
    assert hr.set_exchanger_status(db, ACTOR, "HX-1", "approved")["status"] == "approved"
    assert hr.set_exchanger_status(db, ACTOR, "HX-1", "installed")["status"] == "installed"
    assert [h["code"] for h in hr.list_exchangers(db, status="installed")] == ["HX-1"]
    hr.set_exchanger_status(db, ACTOR, "HX-1", "retired")
    with pytest.raises(ConflictError, match="retired"):
        hr.assess_recovery(db, ACTOR, "HR-2", "HX-1", 1000, 1000, 400, 200)


@pytest.mark.parametrize(
    "kwargs", [{"kind": "magic"}, {"effectiveness_bps": 10001}, {"capex_cents": -1}]
)
def test_add_exchanger_rejects(db: Database, kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        hr.add_exchanger(db, ACTOR, "HX-1", "Plate", **kwargs)  # type: ignore[arg-type]


def test_water_loop_clean_savings() -> None:
    result = wr.simulate_loop(5000, 8000, 5000, 200000, 5, 4000, 3000, 100000)
    assert result["reused_litres"] == 15000 and result["freshwater_litres"] == 0
    assert result["freshwater_saved_litres"] == 15000
    assert result["final_level_litres"] == 1000
    assert result["final_conc_milli_mg_l"] == 50000  # treated inflow concentration
    assert [row["level_litres"] for row in result["days_rows"]] == [200, 400, 600, 800, 1000]


def test_water_loop_blowdown_charged_to_savings() -> None:
    result = wr.simulate_loop(100000, 10000, 0, 50000, 3, 1000, 500, 100000)
    assert result["blowdown_litres"] == 1767
    assert result["freshwater_saved_litres"] == -267  # dirty loop costs water
    assert all(row["conc_milli_mg_l"] <= 50000 for row in result["days_rows"])


def test_water_loop_overflow_and_shortfall() -> None:
    result = wr.simulate_loop(1000, 10000, 0, 10**9, 2, 2000, 500, 0)
    assert result["overflow_litres"] == 2500  # day1 1000, day2 1500
    assert result["reused_litres"] == 1000
    dry = wr.simulate_loop(1000, 5000, 0, 10**9, 3, 0, 400, 0)
    assert dry["reused_litres"] == 0 and dry["freshwater_litres"] == 1200
    assert dry["freshwater_saved_litres"] == 0


def test_water_loop_mass_conserved() -> None:
    result = wr.simulate_loop(10000, 9000, 2000, 10**9, 10, 3000, 2500, 80000)
    inflow = sum(row["inflow_litres"] for row in result["days_rows"])
    assert inflow == result["inflow_litres"] == 27000
    assert (
        result["reused_litres"] + result["final_level_litres"] + result["overflow_litres"] == inflow
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"capacity_litres": 0},
        {"reclaim_bps": 10001},
        {"days": 0},
        {"initial_level": 99999},
    ],
)
def test_simulate_rejects(kwargs: dict[str, int]) -> None:
    base = {
        "capacity_litres": 5000,
        "reclaim_bps": 8000,
        "removal_bps": 0,
        "max_conc_milli_mg_l": 1000,
        "days": 5,
        "rinse_litres": 100,
        "demand_litres": 100,
        "inflow_conc_milli_mg_l": 0,
    }
    with pytest.raises(ValidationError):
        wr.simulate_loop(**{**base, **kwargs})  # type: ignore[arg-type]


def test_steady_state_concentration() -> None:
    assert wr.steady_state_conc(100000, 5000, 8000, 9000) == 62500
    assert wr.steady_state_conc(100000, 0, 10000, 10000) is None  # accumulates forever
    assert wr.steady_state_conc(100000, 10000, 8000, 9000) == 0  # perfect treatment


def make_tank(db: Database) -> None:
    make_plant(db)
    wr.add_tank(
        db,
        ACTOR,
        "TK-1",
        "Rinse reclaim",
        5000,
        8000,
        200000,
        treatment_removal_bps=5000,
        plant_code="NORTH",
    )


def test_run_reuse_simulation_persists_days(db: Database) -> None:
    make_tank(db)
    run = wr.run_reuse_simulation(db, ACTOR, "WR-1", "TK-1", 5, 4000, 3000, 100000)
    assert run["freshwater_saved_litres"] == 15000 and run["tank_code"] == "TK-1"
    assert len(run["days_rows"]) == 5
    assert run["days_rows"][-1]["level_litres"] == 1000
    assert len(wr.list_reuse_runs(db)) == 1
    with pytest.raises(ValidationError):
        wr.run_reuse_simulation(db, ACTOR, "WR-2", "TK-1", 5, 0, 0, 0)


def test_tank_lifecycle_and_retired(db: Database) -> None:
    make_tank(db)
    wr.set_tank_status(db, ACTOR, "TK-1", "approved")
    wr.set_tank_status(db, ACTOR, "TK-1", "installed")
    assert [t["code"] for t in wr.list_tanks(db, status="installed")] == ["TK-1"]
    wr.set_tank_status(db, ACTOR, "TK-1", "retired")
    with pytest.raises(ConflictError, match="retired"):
        wr.run_reuse_simulation(db, ACTOR, "WR-1", "TK-1", 5, 4000, 3000, 100000)


def test_recovery_sensitivity_and_required_effectiveness() -> None:
    rows = hr.recovery_sensitivity(10000, 8000, 600, 150, (5000, 7000, 9000))
    assert [row["gross_saving_cents"] for row in rows] == [443224, 620513, 797802]
    assert rows[1]["marginal_saving_cents"] == 177289
    assert hr.required_effectiveness(1200000, 20000, 24, 125580000) == 6995
    assert hr.required_effectiveness(10**10, 0, 12, 125580000) is None
    assert hr.carbon_saved_kg(103418824, 200) == 20684


def test_water_economics_sensitivity_and_sizing() -> None:
    assert we.loop_economics(15000, 2, 1)["saving_cents"] == 45
    rows = we.reclaim_sensitivity(5000, 5000, 200000, 5, 4000, 3000, 100000, (5000, 8000, 10000))
    assert [row["freshwater_saved_litres"] for row in rows] == [10000, 15000, 15000]
    assert rows[2]["overflow_litres"] == 3000
    assert we.days_until_ceiling(100000, 10000, 0, 50000, 1000, 500, 100000) == 1
    assert we.days_until_ceiling(5000, 8000, 5000, 200000, 4000, 3000, 100000) is None
    sizing = we.recommend_capacity(
        8000, 5000, 200000, 5, 4000, 3000, 100000, (1000, 2000, 5000, 10000)
    )
    assert sizing["recommended_capacity_litres"] == 5000
    assert sizing["best_saved_litres"] == 15000


def test_heat_pump_upgrade() -> None:
    result = hr.heat_pump_upgrade(293020, 3200, 15000)
    assert result["delivered_milli_kwh"] == 426211
    assert result["electricity_milli_kwh"] == 133191
    assert result["electricity_cost_cents"] == 1998
    with pytest.raises(ValidationError):
        hr.heat_pump_upgrade(1000, 1000, 15000)


def test_reuse_fraction_and_contaminant_load() -> None:
    result = wr.simulate_loop(5000, 8000, 5000, 200000, 5, 4000, 3000, 100000)
    assert we.achieved_reuse_bps(result) == 10000
    assert we.contaminant_load_kg(100000, 50000) == 5000  # grams
    assert we.achieved_reuse_bps({"reused_litres": 0, "baseline_freshwater_litres": 0}) == 0
