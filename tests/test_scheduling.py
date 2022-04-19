"""Wash scheduling: sequencing, changeovers, calendars, property checks."""

from __future__ import annotations

import itertools
import random
from datetime import datetime, time, timedelta

import pytest

from linenloop.errors import ValidationError
from linenloop.scheduling import (
    MachineWindow,
    WashJob,
    changeover_minutes,
    job_duration_minutes,
    schedule_jobs,
    sequence_cost,
)

MONDAY = datetime(2027, 2, 1, 6, 0)  # a Monday
PROGRAMS = ("standard", "whites_hot", "colours", "delicate", "thermal_disinfect")


def machine(code: str = "W-1", **kwargs: object) -> MachineWindow:
    kwargs.setdefault("programs", PROGRAMS)
    kwargs.setdefault("capacity_grams", 120000)
    return MachineWindow(code=code, **kwargs)  # type: ignore[arg-type]


def job(code: str, program: str = "standard", grams: int = 20000, due_hours: int = 8) -> WashJob:
    return WashJob(code, program, grams, MONDAY + timedelta(hours=due_hours))


def test_duration_and_changeover_rules() -> None:
    assert job_duration_minutes("standard", 0) == 45
    assert job_duration_minutes("standard", 30000) == 45 + 12
    assert job_duration_minutes("thermal_disinfect", 0) > job_duration_minutes("whites_hot", 0)
    assert changeover_minutes("standard", "standard") == 0
    assert changeover_minutes("thermal_disinfect", "delicate") == 20
    assert changeover_minutes("standard", "colours") == 5
    with pytest.raises(ValidationError):
        job_duration_minutes("steam", 100)


def test_due_order_and_earliest_finish_machine_choice() -> None:
    jobs = [job("B", due_hours=10), job("A", due_hours=2), job("C", due_hours=10)]
    result = schedule_jobs(
        jobs, [machine("W-1"), machine("W-2")], MONDAY, MONDAY + timedelta(days=1)
    )
    assert result.unscheduled == ()
    by_code = {a.job_code: a for a in result.assignments}
    assert by_code["A"].starts_at == MONDAY  # most urgent first
    # B and C run in parallel on the two machines.
    assert by_code["B"].starts_at == MONDAY
    assert by_code["C"].machine_code != by_code["B"].machine_code
    assert result.late_jobs == ()


def test_changeover_charged_between_programs() -> None:
    jobs = [
        job("A", "thermal_disinfect", due_hours=2),
        job("B", "delicate", due_hours=4),
        job("C", "delicate", due_hours=6),
    ]
    result = schedule_jobs(jobs, [machine()], MONDAY, MONDAY + timedelta(days=1))
    by_code = {a.job_code: a for a in result.assignments}
    assert by_code["B"].changeover_minutes == 20
    assert by_code["C"].changeover_minutes == 0
    assert sequence_cost(list(result.assignments))["changeover_minutes"] == 20


def test_shifts_and_blackouts_are_respected() -> None:
    shifts = {0: (time(6, 0), time(14, 0)), 1: (time(6, 0), time(14, 0))}
    blackout = ((MONDAY + timedelta(hours=2), MONDAY + timedelta(hours=4)),)
    jobs = [job(f"J-{i}", grams=60000, due_hours=30) for i in range(6)]
    result = schedule_jobs(
        jobs, [machine(shifts=shifts, blackouts=blackout)], MONDAY, MONDAY + timedelta(days=2)
    )
    for assignment in result.assignments:
        assert assignment.starts_at.time() >= time(6, 0)
        assert assignment.ends_at.time() <= time(14, 0) or assignment.ends_at.date() > MONDAY.date()
        assert not (assignment.starts_at < blackout[0][1] and assignment.ends_at > blackout[0][0])
    assert result.unscheduled == ()


def test_ineligible_and_over_horizon_jobs_reported() -> None:
    jobs = [job("BIG", grams=999999), job("OK")]
    result = schedule_jobs(jobs, [machine()], MONDAY, MONDAY + timedelta(hours=3))
    assert [u.job_code for u in result.unscheduled] == ["BIG"]
    assert "no machine" in result.unscheduled[0].reason
    many = [job(f"J-{i}", due_hours=1) for i in range(20)]
    squeezed = schedule_jobs(many, [machine()], MONDAY, MONDAY + timedelta(hours=2))
    assert squeezed.unscheduled
    assert all(u.reason == "no slot inside the horizon" for u in squeezed.unscheduled)
    assert squeezed.late_jobs  # what did fit still reports lateness honestly


def test_plant_mismatch_is_ineligible() -> None:
    north_job = WashJob("A", "standard", 10000, MONDAY + timedelta(hours=4), plant_code="NORTH")
    south = machine("W-9", plant_code="SOUTH")
    result = schedule_jobs([north_job], [south], MONDAY, MONDAY + timedelta(days=1))
    assert result.unscheduled and result.assignments == ()


def test_seeded_random_schedules_are_feasible() -> None:
    rng = random.Random(20270201)
    for trial in range(60):
        machines = [
            machine(
                f"W-{i}",
                programs=tuple(rng.sample(PROGRAMS, rng.randint(2, 5))),
                capacity_grams=rng.choice([60000, 90000, 120000]),
                shifts={day: (time(6, 0), time(22, 0)) for day in range(6)},
            )
            for i in range(rng.randint(1, 4))
        ]
        jobs = [
            WashJob(
                f"J-{trial}-{i}",
                rng.choice(PROGRAMS),
                rng.randint(5000, 110000),
                MONDAY + timedelta(hours=rng.randint(2, 60)),
            )
            for i in range(rng.randint(1, 25))
        ]
        result = schedule_jobs(jobs, machines, MONDAY, MONDAY + timedelta(days=3))
        assert len(result.assignments) + len(result.unscheduled) == len(jobs)
        by_machine: dict[str, list] = {}
        for assignment in result.assignments:
            by_machine.setdefault(assignment.machine_code, []).append(assignment)
        for placed in by_machine.values():
            placed.sort(key=lambda a: a.starts_at)
            for earlier, later in itertools.pairwise(placed):
                assert (
                    earlier.ends_at + timedelta(minutes=later.changeover_minutes) <= later.starts_at
                )
        job_by_code = {j.code: j for j in jobs}
        machine_by_code = {m.code: m for m in machines}
        for assignment in result.assignments:
            assert machine_by_code[assignment.machine_code].can_run(
                job_by_code[assignment.job_code]
            )
            minutes = int((assignment.ends_at - assignment.starts_at).total_seconds() // 60)
            assert minutes == job_by_code[assignment.job_code].duration_minutes


def test_schedule_metrics_and_validation() -> None:
    jobs = [job("A", due_hours=1), job("B", due_hours=10)]
    result = schedule_jobs(jobs, [machine()], MONDAY, MONDAY + timedelta(days=1))
    assert result.makespan_minutes > 0
    assert result.machine_minutes("W-1") > 0
    assert result.machine_minutes("NOPE") == 0
    utilisation = result.utilisation_bps("W-1")
    assert utilisation is not None and 0 < utilisation < 10000
    empty = schedule_jobs([], [machine()], MONDAY, MONDAY + timedelta(days=1))
    assert empty.makespan_minutes == 0
    with pytest.raises(ValidationError, match="horizon"):
        schedule_jobs(jobs, [machine()], MONDAY, MONDAY)
    with pytest.raises(ValidationError, match="unique"):
        schedule_jobs([job("A"), job("A")], [machine()], MONDAY, MONDAY + timedelta(days=1))
    with pytest.raises(ValidationError, match="unknown wash program"):
        schedule_jobs(
            [WashJob("X", "steam", 1000, MONDAY)], [machine()], MONDAY, MONDAY + timedelta(days=1)
        )
