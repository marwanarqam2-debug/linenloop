"""Plant simulation: queueing, shifts, lateness, seeded arrivals."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.machine_calendar import set_machine_shift
from linenloop.machines import add_machine
from linenloop.plant_arrivals import (
    even_jobs,
    load_plant_machines,
    poisson_jobs,
    simulate_plant_db,
)
from linenloop.plant_sim import JobSpec, MachineSpec, ShiftWindow, simulate_plant
from linenloop.plants import add_plant


def _machine(code: str = "W-1", capacity: int = 100000, **kwargs) -> MachineSpec:  # type: ignore[no-untyped-def]
    return MachineSpec(code=code, capacity_grams=capacity, **kwargs)


def _job(
    code: str, arrival: int, due: int, load: int = 50000, program: str = "standard"
) -> JobSpec:
    return JobSpec(
        code=code,
        load_grams=load,
        program=program,
        arrival_minute=arrival,
        due_minute=due,
    )


def test_single_machine_fifo_waits_and_throughput() -> None:
    # Standard cycle is 45 minutes; three jobs arrive together.
    jobs = [_job("J-1", 0, 1000), _job("J-2", 0, 1000), _job("J-3", 0, 1000)]
    result = simulate_plant([_machine()], jobs, horizon_days=1)
    assert result["jobs_completed"] == 3
    assert result["jobs_unfinished"] == 0
    assert result["completed_grams"] == 150000
    assert result["throughput_milli_kg_per_day"] == 150000
    # Waits are 0, 45, 90.
    assert result["wait_minutes"]["mean_milli"] == 45000
    assert result["wait_minutes"]["p50"] == 45
    assert result["wait_minutes"]["p90"] == 90
    machine = result["machines"][0]
    assert machine["busy_minutes"] == 135
    assert machine["staffed_minutes"] == 1440
    assert machine["utilisation_bps"] == 938  # 135/1440, rounded
    assert result["bottleneck_machine"] == "W-1"
    assert result["late_jobs"] == 0


def test_late_jobs_and_unservable_jobs() -> None:
    jobs = [
        _job("J-1", 0, 30),  # finishes at 45, 15 late
        _job("J-2", 0, 1000, load=200000),  # fits no machine
        _job("J-3", 0, 1000, program="delicate"),  # no machine runs it
    ]
    result = simulate_plant([_machine()], jobs, horizon_days=1)
    assert result["jobs_completed"] == 1
    assert result["late_jobs"] == 1
    assert result["late_job_codes"] == ["J-1"]
    assert result["max_lateness_minutes"] == 15
    assert result["jobs_unservable"] == 2
    assert result["unservable_jobs"] == ["J-2", "J-3"]


def test_eligibility_skipping_lets_small_jobs_pass() -> None:
    # A delicate job queues first but only W-2 can run it; standard
    # work on W-1 must not wait behind it.
    machines = [
        _machine("W-1", programs=("standard",)),
        _machine("W-2", programs=("delicate",)),
    ]
    jobs = [
        _job("J-1", 0, 1000, program="delicate"),
        _job("J-2", 0, 1000),
        _job("J-3", 0, 1000),
    ]
    result = simulate_plant(machines, jobs, horizon_days=1)
    assert result["jobs_completed"] == 3
    by_machine = {row["machine"]: row for row in result["machines"]}
    assert by_machine["W-1"]["jobs_completed"] == 2
    assert by_machine["W-2"]["jobs_completed"] == 1


def test_shift_windows_gate_starts_and_flag_overrun() -> None:
    # Shift 06:00-07:00 on Mondays; horizon starts Monday.
    machine = _machine(shifts=(ShiftWindow(0, 360, 420),))
    jobs = [
        _job("J-1", 0, 5000),  # waits for shift, runs 360-405
        _job("J-2", 0, 5000),  # starts 405, finishes 450: 30 overrun
        _job("J-3", 0, 5000),  # cannot start after 420; next Monday is
        # outside the 1-day horizon, so it stays queued.
    ]
    result = simulate_plant([machine], jobs, horizon_days=1, start_weekday=0)
    assert result["jobs_completed"] == 2
    assert result["jobs_queued_at_horizon"] == 1
    assert result["overrun_jobs"] == 1
    assert result["overrun_minutes"] == 30
    machine_row = result["machines"][0]
    assert machine_row["staffed_minutes"] == 60
    assert machine_row["busy_minutes"] == 90
    # Overrun pushes utilisation past 100%: the overtime signal.
    assert machine_row["utilisation_bps"] == 15000
    assert result["wait_minutes"]["p50"] == 360


def test_weekend_horizon_with_weekday_shifts() -> None:
    machine = _machine(shifts=tuple(ShiftWindow(day, 360, 1320) for day in range(5)))
    jobs = even_jobs(2, 2, 50000, "standard")
    result = simulate_plant([machine], jobs, horizon_days=2, start_weekday=5)
    assert result["jobs_completed"] == 0
    assert result["jobs_queued_at_horizon"] == 4
    assert result["machines"][0]["staffed_minutes"] == 0
    assert result["machines"][0]["utilisation_bps"] is None


def test_unfinished_at_horizon_not_credited() -> None:
    jobs = [_job("J-1", 1430, 5000)]  # starts, still running at 1440
    result = simulate_plant([_machine()], jobs, horizon_days=1)
    assert result["jobs_completed"] == 0
    assert result["jobs_running_at_horizon"] == 1
    assert result["completed_grams"] == 0
    assert result["machines"][0]["busy_minutes"] == 10


def test_validation_is_loud() -> None:
    with pytest.raises(ValidationError):
        simulate_plant([], [_job("J-1", 0, 10)], 1)
    with pytest.raises(ValidationError):
        simulate_plant([_machine(), _machine()], [], 1)
    with pytest.raises(ValidationError):
        simulate_plant([_machine()], [_job("J-1", 10, 5)], 1)
    with pytest.raises(ValidationError):
        simulate_plant([_machine()], [_job("J-1", 0, 10, program="bogus")], 1)
    with pytest.raises(ValidationError):
        simulate_plant([_machine(shifts=(ShiftWindow(0, 600, 600),))], [], 1)
    with pytest.raises(ValidationError):
        simulate_plant([_machine()], [], 0)


def test_cycle_override_changes_timing() -> None:
    jobs = [_job("J-1", 0, 100), _job("J-2", 0, 100)]
    result = simulate_plant([_machine()], jobs, 1, cycle_minutes={"standard": 10})
    assert result["machines"][0]["busy_minutes"] == 20
    assert result["wait_minutes"]["max"] == 10


def test_poisson_jobs_reproducible_and_seed_sensitive() -> None:
    first = poisson_jobs(7, 20000, 50000, "standard", seed=7)
    replay = poisson_jobs(7, 20000, 50000, "standard", seed=7)
    other = poisson_jobs(7, 20000, 50000, "standard", seed=8)
    assert first == replay
    assert first != other
    # Mean 20/day over 7 days: count within a generous Poisson band
    # (mean 140, stdev ~11.8; +/-50 is over 4 sigma).
    assert 90 <= len(first) <= 190
    assert all(0 <= job.arrival_minute < 7 * 1440 for job in first)
    arrivals = [job.arrival_minute for job in first]
    assert arrivals == sorted(arrivals)


def test_poisson_simulation_reproducible() -> None:
    machines = [_machine("W-1"), _machine("W-2")]
    jobs = poisson_jobs(3, 30000, 60000, "standard", seed=11)
    first = simulate_plant(machines, jobs, 3)
    second = simulate_plant(machines, poisson_jobs(3, 30000, 60000, "standard", seed=11), 3)
    assert first == second
    assert first["jobs_completed"] > 0


def _seed_plant(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", daily_capacity_grams=2000000)
    add_machine(
        db, ACTOR, "W-1", "NORTH", "Washer 1", "washer", 120000, programs="standard,whites_hot"
    )
    add_machine(
        db, ACTOR, "W-2", "NORTH", "Washer 2", "washer", 80000, programs="standard,delicate"
    )
    set_machine_shift(db, ACTOR, "W-1", "mon,tue,wed,thu,fri", "06:00", "22:00")


def test_load_plant_machines_from_registry(db: Database) -> None:
    _seed_plant(db)
    specs = load_plant_machines(db, "NORTH")
    assert [spec.code for spec in specs] == ["W-1", "W-2"]
    assert specs[0].programs == ("standard", "whites_hot")
    assert len(specs[0].shifts) == 5
    assert specs[0].shifts[0].start_minute == 360
    assert specs[0].shifts[0].end_minute == 1320
    assert specs[1].shifts == ()


def test_simulate_plant_db_even_and_poisson(db: Database) -> None:
    _seed_plant(db)
    even = simulate_plant_db(db, "NORTH", 5, 10, 60000, "standard", seed=3)
    assert even["plant_code"] == "NORTH"
    assert even["arrival_mode"] == "even"
    assert even["jobs_offered"] == 50
    assert even["jobs_completed"] == 50
    poisson = simulate_plant_db(db, "NORTH", 5, 10, 60000, "standard", seed=3, poisson=True)
    replay = simulate_plant_db(db, "NORTH", 5, 10, 60000, "standard", seed=3, poisson=True)
    assert poisson == replay
    assert poisson["arrival_mode"] == "poisson"


def test_simulate_plant_db_refuses_oversized_load_and_program(db: Database) -> None:
    _seed_plant(db)
    with pytest.raises(ValidationError):
        simulate_plant_db(db, "NORTH", 1, 1, 200000, "standard")
    with pytest.raises(ValidationError):
        simulate_plant_db(db, "NORTH", 1, 1, 50000, "thermal_disinfect")
    add_plant(db, ACTOR, "EMPTY", "Empty plant")
    with pytest.raises(ValidationError):
        simulate_plant_db(db, "EMPTY", 1, 1, 50000, "standard")
