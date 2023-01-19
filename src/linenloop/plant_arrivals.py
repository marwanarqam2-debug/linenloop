"""Arrival processes and the database fleet loader for plant simulation.

The engine in :mod:`linenloop.plant_sim` is pure: specs in, summary
out. This module owns the two impure edges -- generating arrival
streams (even spacing or a seeded Poisson process) and reading a
plant's real machine fleet and shift windows from the database -- so
the engine stays replayable from its inputs alone.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.plant_sim import (
    MAX_HORIZON_DAYS,
    MAX_JOBS,
    JobSpec,
    MachineSpec,
    ShiftWindow,
    simulate_plant,
)
from linenloop.plants import get_plant
from linenloop.sim_core import MINUTES_PER_DAY, RngStreams


def even_jobs(
    days: int,
    jobs_per_day: int,
    load_grams: int,
    program: str,
    *,
    first_minute_of_day: int = 360,
    interval_minutes: int = 30,
    turnaround_minutes: int = 720,
) -> list[JobSpec]:
    """Deterministic arrivals: the same load pattern every day."""
    v.require_int(days, "days", 1, MAX_HORIZON_DAYS)
    v.require_int(jobs_per_day, "jobs per day", 0, 10000)
    v.require_int(load_grams, "load grams", 1, 100000000)
    v.require_choice(program, WASH_PROGRAMS, "wash program")
    v.require_int(first_minute_of_day, "first minute of day", 0, MINUTES_PER_DAY - 1)
    v.require_int(interval_minutes, "interval minutes", 1, MINUTES_PER_DAY)
    v.require_int(turnaround_minutes, "turnaround minutes", 1, 30 * MINUTES_PER_DAY)
    jobs: list[JobSpec] = []
    for day in range(days):
        for index in range(jobs_per_day):
            arrival = day * MINUTES_PER_DAY + first_minute_of_day + index * interval_minutes
            jobs.append(
                JobSpec(
                    code=f"J-{day + 1:03d}-{index + 1:03d}",
                    load_grams=load_grams,
                    program=program,
                    arrival_minute=arrival,
                    due_minute=arrival + turnaround_minutes,
                )
            )
    return jobs


def poisson_jobs(
    days: int,
    arrivals_per_day_milli: int,
    load_grams: int,
    program: str,
    *,
    seed: int,
    turnaround_minutes: int = 720,
    load_jitter_bps: int = 0,
) -> list[JobSpec]:
    """Seeded Poisson arrivals over the whole horizon.

    Inter-arrival gaps are exponential draws rounded to whole minutes;
    rounding can produce simultaneous arrivals, which the event queue
    orders by scheduling sequence, so replay stays exact. Optional load
    jitter varies each load by up to ``load_jitter_bps`` either way.
    """
    v.require_int(days, "days", 1, MAX_HORIZON_DAYS)
    v.require_int(arrivals_per_day_milli, "arrivals per day milli", 1, 10000000)
    v.require_int(load_grams, "load grams", 1, 100000000)
    v.require_choice(program, WASH_PROGRAMS, "wash program")
    v.require_int(turnaround_minutes, "turnaround minutes", 1, 30 * MINUTES_PER_DAY)
    v.require_int(load_jitter_bps, "load jitter bps", 0, 9000)
    rng = RngStreams(seed).stream("arrivals")
    mean_gap = MINUTES_PER_DAY * 1000 / arrivals_per_day_milli
    horizon = days * MINUTES_PER_DAY
    jobs: list[JobSpec] = []
    clock = 0.0
    while len(jobs) < MAX_JOBS:
        clock += rng.expovariate(1.0 / mean_gap)
        arrival = round(clock)
        if arrival >= horizon:
            break
        load = load_grams
        if load_jitter_bps:
            spread = load_grams * load_jitter_bps // 10000
            load = max(1, load_grams + rng.randint(-spread, spread))
        jobs.append(
            JobSpec(
                code=f"J-{len(jobs) + 1:05d}",
                load_grams=load,
                program=program,
                arrival_minute=arrival,
                due_minute=arrival + turnaround_minutes,
            )
        )
    return jobs


def load_plant_machines(db: Database, plant_code: str) -> list[MachineSpec]:
    """Active machines at a plant, with their recorded shifts."""
    plant = get_plant(db, plant_code)
    rows = db.query(
        "SELECT id, code, capacity_grams, programs FROM machines"
        " WHERE plant_id = ? AND status = 'active' ORDER BY code",
        (plant["id"],),
    )
    if not rows:
        raise ValidationError(f"plant {plant_code} has no active machines to simulate")
    specs: list[MachineSpec] = []
    for row in rows:
        shift_rows = db.query(
            "SELECT weekday, start_time, end_time FROM machine_shifts"
            " WHERE machine_id = ? ORDER BY weekday",
            (row["id"],),
        )
        shifts = tuple(
            ShiftWindow(
                weekday=int(s["weekday"]),
                start_minute=_time_to_minute(str(s["start_time"])),
                end_minute=_time_to_minute(str(s["end_time"])),
            )
            for s in shift_rows
        )
        specs.append(
            MachineSpec(
                code=str(row["code"]),
                capacity_grams=int(row["capacity_grams"]),
                programs=tuple(str(row["programs"]).split(",")),
                shifts=shifts,
            )
        )
    return specs


def _time_to_minute(value: str) -> int:
    hours, _, minutes = value.partition(":")
    return int(hours) * 60 + int(minutes)


def simulate_plant_db(
    db: Database,
    plant_code: str,
    days: int,
    jobs_per_day: int,
    load_grams: int,
    program: str = "standard",
    *,
    seed: int = 1,
    poisson: bool = False,
    turnaround_minutes: int = 720,
    start_weekday: int = 0,
) -> dict[str, Any]:
    """Ad-hoc plant run from the registered fleet and numeric inputs.

    A generated load that fits no eligible machine is refused here
    (rather than counted unservable) because in an ad-hoc run it almost
    certainly means a mistyped load, not a planning insight.
    """
    machines = load_plant_machines(db, plant_code)
    v.require_choice(program, WASH_PROGRAMS, "wash program")
    eligible = [m for m in machines if program in m.programs]
    if not eligible:
        raise ValidationError(f"no active machine at {plant_code} runs {program}")
    largest = max(m.capacity_grams for m in eligible)
    if load_grams > largest:
        raise ValidationError(
            f"load {load_grams}g exceeds the largest {program} machine at {plant_code} ({largest}g)"
        )
    if poisson:
        jobs = poisson_jobs(
            days,
            jobs_per_day * 1000,
            load_grams,
            program,
            seed=seed,
            turnaround_minutes=turnaround_minutes,
        )
    else:
        jobs = even_jobs(
            days,
            jobs_per_day,
            load_grams,
            program,
            turnaround_minutes=turnaround_minutes,
        )
    result = simulate_plant(machines, jobs, days, start_weekday=start_weekday)
    result.update(
        {
            "plant_code": plant_code,
            "program": program,
            "seed": seed,
            "arrival_mode": "poisson" if poisson else "even",
            "load_grams": load_grams,
            "jobs_per_day": jobs_per_day,
        }
    )
    return result
