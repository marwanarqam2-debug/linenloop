"""Seeded property tests: invariants across the energy models."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import pytest

from linenloop import abatement as ab
from linenloop import demand_response as dr
from linenloop import heat_recovery as hr
from linenloop import tariff_billing, tariffs
from linenloop import water_reuse as wr
from linenloop.db import Database
from test_energy_tariffs import make_tou


@pytest.mark.parametrize("seed", range(10))
def test_water_mass_and_quality_invariants(seed: int) -> None:
    rng = random.Random(7000 + seed)
    capacity = rng.choice([1000, 5000, 20000])
    result = wr.simulate_loop(
        capacity,
        rng.randrange(0, 10001, 500),
        rng.randrange(0, 10001, 500),
        rng.choice([50000, 200000]),
        30,
        rng.randrange(0, 6000, 250),
        rng.randrange(0, 6000, 250),
        rng.randrange(0, 200001, 10000),
    )
    rows = result["days_rows"]
    assert all(0 <= row["level_litres"] <= capacity for row in rows)
    assert (
        result["reused_litres"] + result["final_level_litres"] + result["overflow_litres"]
        == result["inflow_litres"]
    )
    assert (
        result["freshwater_saved_litres"]
        == result["baseline_freshwater_litres"] - result["freshwater_litres"]
    )


@pytest.mark.parametrize("seed", range(8))
def test_curve_monotonic_and_sorted(seed: int) -> None:
    rng = random.Random(8000 + seed)
    measures = [
        {
            "code": f"M{i}",
            "id": i,
            "capex_cents": rng.randrange(0, 3000000, 1000),
            "lifetime_years": rng.randint(3, 20),
            "annual_opex_cents": rng.randrange(0, 50000, 1000),
            "energy_saved_milli_kwh_per_year": rng.randrange(0, 40000000, 100000),
            "abatement_kg_per_year": rng.randrange(1000, 80000, 1000),
        }
        for i in range(rng.randint(1, 12))
    ]
    curve = ab.build_curve(measures, 800, 15000, target_kg=50000)
    macs = [line["cents_per_tonne"] for line in curve["lines"]]
    cumulative = [line["cumulative_kg"] for line in curve["lines"]]
    assert macs == sorted(macs)
    assert cumulative == sorted(cumulative)
    assert curve["total_abatement_kg"] == sum(m["abatement_kg_per_year"] for m in measures)
    if curve["target_reached"]:
        assert curve["selected_kg"] >= 50000


@pytest.mark.parametrize("seed", range(8))
def test_settlement_money_invariants(seed: int) -> None:
    rng = random.Random(9000 + seed)
    result = dr.settlement(
        rng.randrange(1000, 200000, 1000),
        rng.choice([30, 60, 120, 240]),
        rng.randrange(0, 500000, 1000),
        rng.randrange(0, 500000, 1000),
        rng.randrange(0, 100000, 1000),
        rng.randrange(0, 100000, 1000),
    )
    assert result["net_cents"] == result["incentive_cents"] - result["penalty_cents"]
    assert result["paid_milli_kwh"] + result["shortfall_milli_kwh"] == result["committed_milli_kwh"]
    assert result["incentive_cents"] >= 0 and result["penalty_cents"] >= 0


@pytest.mark.parametrize("seed", range(8))
def test_heat_recovery_never_exceeds_maximum(seed: int) -> None:
    rng = random.Random(10000 + seed)
    balance = hr.heat_balance(
        rng.randrange(100, 50000),
        rng.randrange(100, 50000),
        rng.randint(300, 900),
        rng.randint(0, 299),
        rng.randrange(0, 10001, 250),
        rng.randrange(0, 5001, 250),
    )
    assert 0 <= balance["recovered_milli_kwh"] <= balance["max_milli_kwh"]
    assert balance["approach_deci_c"] >= 0


def test_billing_conserves_energy_random_intervals(db: Database) -> None:
    make_tou(db)
    tariff = tariffs.get_tariff(db, "TOU")
    bands = tariffs.tariff_bands(db, int(tariff["id"]))
    rng = random.Random(4242)
    intervals = []
    cursor = datetime(2027, 1, 4)
    for _ in range(40):
        minutes = rng.choice([15, 30, 60, 137, 360])
        intervals.append((cursor, minutes, rng.randrange(0, 200000)))
        cursor += timedelta(minutes=minutes)
    bill = tariff_billing.bill_intervals(tariff, bands, intervals, 3)
    assert bill["consumption_milli_kwh"] == sum(milli for _, _, milli in intervals)
    assert sum(line["milli_kwh"] for line in bill["bands"]) == bill["consumption_milli_kwh"]
    assert (
        bill["total_cents"] == bill["energy_cents"] + bill["demand_cents"] + bill["standing_cents"]
    )
