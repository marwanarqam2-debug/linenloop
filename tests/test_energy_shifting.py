"""Load shifting: exact optima, capacity, seeded never-worse property."""

from __future__ import annotations

import random

import pytest

from conftest import ACTOR
from linenloop import load_shift_analysis as lsa
from linenloop import load_shifting as ls
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from test_energy_tariffs import make_tou

PRICES = [8000] * 360 + [20000] * 960 + [8000] * 120  # night/day/late


def job(code: str, earliest: int, latest: int, duration: int, power: int, baseline: int) -> ls.Job:
    return ls.Job(code, earliest, latest, duration, power, baseline)


def test_parse_jobs() -> None:
    jobs = ls.parse_jobs("W1=00:00,12:00,60,100000,08:00;W2=06:00,18:00,45,50000,09:00")
    assert jobs[0].code == "W1" and jobs[0].baseline_start == 480
    assert jobs[1].duration == 45 and jobs[1].power_milli_kw == 50000
    for bad in ("W1=00:00,12:00,60", "W1=00:00,12:00,x,5,08:00", "nonsense"):
        with pytest.raises(ValidationError):
            ls.parse_jobs(bad)


@pytest.mark.parametrize(
    "jobs,slot",
    [
        ([job("A", 0, 60, 120, 1000, 0)], 15),  # cannot fit window
        ([job("A", 0, 720, 50, 1000, 0)], 15),  # duration off-slot
        ([job("A", 0, 720, 60, 1000, 500)], 15),  # baseline outside window end
        ([job("A", 0, 720, 60, 0, 0)], 15),  # zero power
        ([job("A", 0, 720, 60, 1000, 0), job("A", 0, 720, 60, 1000, 60)], 15),  # dup code
        ([job("A", 0, 720, 60, 1000, 0)], 7),  # slot does not divide day
    ],
)
def test_validate_jobs_rejects(jobs: list[ls.Job], slot: int) -> None:
    with pytest.raises(ValidationError):
        ls.validate_jobs(jobs, slot)


def test_exact_optimum_moves_to_night() -> None:
    jobs = [job("W1", 0, 720, 60, 100000, 480), job("W2", 0, 720, 60, 100000, 540)]
    result = ls.optimise(jobs, PRICES, 1200000)
    assert result["method"] == "exact"
    assert result["starts"] == [0, 60]
    assert result["baseline_cost_cents"] == 124000
    assert result["optimised_cost_cents"] == 121600
    assert result["savings_cents"] == 2400
    assert result["baseline_peak_milli_kw"] == result["optimised_peak_milli_kw"] == 100000


def test_demand_charge_spreads_jobs() -> None:
    # No price spread: only the demand charge matters, so jobs must not
    # overlap even though energy cost is identical anywhere.
    flat = [10000] * 1440
    jobs = [job("A", 0, 720, 60, 100000, 480), job("B", 0, 720, 60, 100000, 480)]
    result = ls.optimise(jobs, flat, 1200000)
    assert result["baseline_peak_milli_kw"] == 200000
    assert result["optimised_peak_milli_kw"] == 100000
    assert result["savings_cents"] == 120000


def test_capacity_cap_respected_and_baseline_checked() -> None:
    jobs = [job("A", 0, 720, 60, 80000, 480), job("B", 0, 720, 60, 80000, 540)]
    result = ls.optimise(jobs, PRICES, 0, capacity_milli_kw=100000)
    assert result["optimised_peak_milli_kw"] <= 100000
    overlapping = [job("A", 0, 720, 60, 80000, 480), job("B", 0, 720, 60, 80000, 480)]
    with pytest.raises(ConflictError, match="baseline"):
        ls.optimise(overlapping, PRICES, 0, capacity_milli_kw=100000)
    with pytest.raises(ConflictError, match="exceeds"):
        ls.optimise(jobs, PRICES, 0, capacity_milli_kw=50000)


def test_already_optimal_baseline_kept() -> None:
    jobs = [job("A", 0, 360, 60, 50000, 0)]
    result = ls.optimise(jobs, PRICES, 0)
    assert result["savings_cents"] == 0 and result["starts"] == [0]


def test_objective_exact_numerator() -> None:
    jobs = [job("A", 0, 720, 60, 60000, 480)]
    numerator, peak = ls.objective(jobs, [480], PRICES, 1000000)
    # energy: 60000 milli-kW * 60 min * 20000 mc = 72e9; demand peak
    # 60000 * 1e6 mc * 60 = 3.6e12; total / 60e6 = 61200 cents.
    assert peak == 60000 and ls.cost_cents(numerator) == 61200


def random_jobs(rng: random.Random, count: int) -> list[ls.Job]:
    jobs = []
    for index in range(count):
        duration = rng.choice([30, 45, 60, 90, 120])
        earliest = rng.randrange(0, 720, 15)
        latest = min(1440, earliest + duration + rng.randrange(0, 600, 15))
        baseline = rng.randrange(earliest, latest - duration + 1, 15)
        jobs.append(
            job(
                f"J{index}",
                earliest,
                latest,
                duration,
                rng.choice([20000, 50000, 80000, 120000]),
                baseline,
            )
        )
    return jobs


@pytest.mark.parametrize("seed", range(12))
def test_optimiser_never_worse_than_baseline(seed: int) -> None:
    rng = random.Random(1000 + seed)
    prices = [rng.choice([5000, 8000, 12000, 20000, 30000]) for _ in range(96)]
    minute_prices = [price for price in prices for _ in range(15)]
    jobs = random_jobs(rng, rng.randint(1, 7))
    demand = rng.choice([0, 500000, 1500000])
    result = ls.optimise(jobs, minute_prices, demand)
    assert result["optimised_numerator"] <= result["baseline_numerator"]
    assert result["savings_cents"] >= 0
    for one, start in zip(jobs, result["starts"], strict=True):
        assert one.earliest <= start <= one.latest_finish - one.duration
        assert start % 15 == 0


@pytest.mark.parametrize("seed", range(6))
def test_greedy_path_never_worse_and_feasible(seed: int) -> None:
    # Wide windows push the search space past the exact limit.
    rng = random.Random(5000 + seed)
    jobs = [
        job(f"J{i}", 0, 1440, 60, rng.choice([40000, 70000, 100000]), rng.randrange(0, 1380, 60))
        for i in range(9)
    ]
    capacity = 250000
    # Repair baseline feasibility by staggering if needed.
    if max(ls._profile(jobs, [j.baseline_start for j in jobs])) > capacity:
        jobs = [job(j.code, 0, 1440, 60, j.power_milli_kw, i * 120) for i, j in enumerate(jobs)]
    result = ls.optimise(jobs, PRICES, 800000, slot=60, capacity_milli_kw=capacity)
    assert result["method"] in ("greedy+local", "baseline")
    assert result["optimised_numerator"] <= result["baseline_numerator"]
    assert result["optimised_peak_milli_kw"] <= capacity


def test_plan_shift_persists(db: Database) -> None:
    make_tou(db, demand_millicents_per_kw=1200000)
    plan = ls.plan_shift(
        db,
        ACTOR,
        "SP-1",
        "TOU",
        "2027-01-04",
        "W1=00:00,12:00,60,100000,08:00;W2=00:00,12:00,60,100000,09:00",
    )
    assert plan["savings_cents"] == 2400 and plan["jobs_n"] == 2
    assert [(j["job_code"], j["chosen_start"]) for j in plan["jobs"]] == [
        ("W1", "00:00"),
        ("W2", "01:00"),
    ]
    assert plan["jobs"][0]["energy_milli_kwh"] == 100000
    assert len(ls.list_shift_plans(db)) == 1
    audit = db.query("SELECT action FROM audit_log WHERE action = 'energy.shift_plan'")
    assert len(audit) == 1


def test_plan_shift_retired_tariff(db: Database) -> None:
    make_tou(db)
    from linenloop import tariffs

    tariffs.set_tariff_status(db, ACTOR, "TOU", "retired")
    with pytest.raises(ConflictError, match="retired"):
        ls.plan_shift(db, ACTOR, "SP-1", "TOU", "2027-01-04", "W1=00:00,12:00,60,1000,08:00")


def test_shift_sensitivity_and_flexibility() -> None:
    jobs = ls.parse_jobs("W1=00:00,12:00,60,100000,08:00;W2=00:00,12:00,45,50000,09:00")
    rows = lsa.shift_sensitivity(jobs, PRICES, 0)
    assert [row["feasible"] for row in rows] == [False, False, True]
    assert rows[2]["savings_cents"] == 1650
    flex = lsa.flexibility(jobs)
    assert flex["total_slack_minutes"] == 1335 and flex["movable_bps"] == 10000
    assert flex["total_energy_milli_kwh"] == 137500


def test_carbon_adjusted_prices() -> None:
    assert lsa.carbon_adjusted_prices([8000, 20000], [400, 100], 5000) == [10000, 20500]
    with pytest.raises(ValidationError):
        lsa.carbon_adjusted_prices([8000], [400, 100], 5000)


def test_plan_week() -> None:
    jobs = ls.parse_jobs("W1=00:00,12:00,60,100000,08:00")
    week = lsa.plan_week(jobs, [PRICES] * 7, 0)
    assert week["savings_cents"] == 7 * 1200
    assert len(week["days"]) == 7 and week["days"][0]["weekday"] == "mon"
    with pytest.raises(ValidationError):
        lsa.plan_week(jobs, [PRICES] * 6, 0)
