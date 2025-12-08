"""Plant simulation: wash jobs queueing for machines across shifts.

The model is deliberately small enough to explain to a plant manager:
a job is one machine load (grams, programme, arrival, due minute); a
machine runs one job at a time for the programme's cycle minutes; a job
may only *start* inside one of the machine's shift windows, but a cycle
that starts in-shift runs to completion and any overrun past shift end
is flagged rather than paused -- real washers do not pause mid-cycle,
and the overrun is exactly the overtime signal planners need.

Dispatch is FIFO with eligibility skipping: the earliest queued job a
free machine can actually run (programme supported, load fits) starts
next, so one oversized delicate load cannot block every standard load
behind it. Jobs no machine could ever run are counted unservable at
arrival instead of queueing forever and poisoning the wait statistics.

All arithmetic is integer minutes/grams; arrivals are either an explicit
list or a seeded Poisson process, so a run replays exactly from its seed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.sim_core import (
    MINUTES_PER_DAY,
    Event,
    Resource,
    Simulation,
)
from linenloop.sim_stats import bps_of, summary_stats

# Default cycle minutes per programme when a scenario does not override
# them: thermal disinfection is the long pole, delicates the shortest.
DEFAULT_CYCLE_MINUTES: dict[str, int] = {
    "standard": 45,
    "whites_hot": 60,
    "colours": 40,
    "delicate": 35,
    "thermal_disinfect": 75,
}
MAX_HORIZON_DAYS = 366
MAX_JOBS = 200000


@dataclass(frozen=True)
class ShiftWindow:
    """One weekday operating window, minutes from midnight."""

    weekday: int  # 0 = Monday .. 6 = Sunday
    start_minute: int
    end_minute: int


@dataclass(frozen=True)
class MachineSpec:
    """A machine as the simulator sees it.

    Empty ``shifts`` means the machine may start work at any minute
    (a 24-hour line, or a plant that never recorded shifts); naming
    shifts restricts starts to those windows.
    """

    code: str
    capacity_grams: int
    programs: tuple[str, ...] = ("standard",)
    shifts: tuple[ShiftWindow, ...] = ()


@dataclass(frozen=True)
class JobSpec:
    """One machine load: arrival and due are minutes from day 0 00:00."""

    code: str
    load_grams: int
    program: str
    arrival_minute: int
    due_minute: int


def _validate_machines(machines: list[MachineSpec]) -> None:
    if not machines:
        raise ValidationError("plant simulation needs at least one machine")
    seen: set[str] = set()
    for machine in machines:
        v.require_code(machine.code, "machine code")
        if machine.code in seen:
            raise ValidationError(f"machine {machine.code} is listed twice")
        seen.add(machine.code)
        v.require_int(machine.capacity_grams, "capacity grams", 1, 100000000)
        if not machine.programs:
            raise ValidationError(f"machine {machine.code} runs no programmes")
        for program in machine.programs:
            v.require_choice(program, WASH_PROGRAMS, "wash program")
        weekdays: set[int] = set()
        for shift in machine.shifts:
            v.require_int(shift.weekday, "weekday", 0, 6)
            v.require_int(shift.start_minute, "shift start", 0, MINUTES_PER_DAY - 1)
            v.require_int(shift.end_minute, "shift end", 1, MINUTES_PER_DAY)
            if shift.end_minute <= shift.start_minute:
                raise ValidationError(
                    f"machine {machine.code} shift must end after it starts (no overnight shifts)"
                )
            if shift.weekday in weekdays:
                raise ValidationError(
                    f"machine {machine.code} has two shifts on weekday {shift.weekday}"
                )
            weekdays.add(shift.weekday)


def _validate_jobs(jobs: list[JobSpec]) -> None:
    if len(jobs) > MAX_JOBS:
        raise ValidationError(f"plant simulation is capped at {MAX_JOBS} jobs")
    seen: set[str] = set()
    for job in jobs:
        v.require_code(job.code, "job code")
        if job.code in seen:
            raise ValidationError(f"job {job.code} is listed twice")
        seen.add(job.code)
        v.require_int(job.load_grams, "load grams", 1, 100000000)
        v.require_choice(job.program, WASH_PROGRAMS, "wash program")
        v.require_int(job.arrival_minute, "arrival minute", minimum=0)
        v.require_int(job.due_minute, "due minute", minimum=0)
        if job.due_minute < job.arrival_minute:
            raise ValidationError(f"job {job.code} is due before it arrives")


def _cycle_table(overrides: dict[str, int] | None) -> dict[str, int]:
    table = dict(DEFAULT_CYCLE_MINUTES)
    for program, minutes in (overrides or {}).items():
        v.require_choice(program, WASH_PROGRAMS, "wash program")
        table[program] = v.require_int(minutes, "cycle minutes", 1, MINUTES_PER_DAY)
    return table


def _shift_minutes(machine: MachineSpec, horizon_days: int, start_weekday: int) -> int:
    """Staffed minutes in the horizon; 24h machines count the full window."""
    if not machine.shifts:
        return horizon_days * MINUTES_PER_DAY
    by_weekday = {s.weekday: s.end_minute - s.start_minute for s in machine.shifts}
    return sum(by_weekday.get((start_weekday + day) % 7, 0) for day in range(horizon_days))


def _can_start(machine: MachineSpec, minute: int, start_weekday: int) -> bool:
    if not machine.shifts:
        return True
    weekday = (start_weekday + minute // MINUTES_PER_DAY) % 7
    minute_of_day = minute % MINUTES_PER_DAY
    return any(
        s.weekday == weekday and s.start_minute <= minute_of_day < s.end_minute
        for s in machine.shifts
    )


def _overrun_minutes(machine: MachineSpec, finish: int, start_weekday: int) -> int:
    """Minutes a finishing cycle ran past its shift end (0 if in-shift)."""
    if not machine.shifts:
        return 0
    weekday = (start_weekday + finish // MINUTES_PER_DAY) % 7
    minute_of_day = finish % MINUTES_PER_DAY
    for shift in machine.shifts:
        if shift.weekday == weekday and minute_of_day > shift.end_minute:
            return minute_of_day - shift.end_minute
    # Finished on a day with no shift at all: the whole tail past
    # midnight is overrun from yesterday's window.
    if all(s.weekday != weekday for s in machine.shifts):
        return minute_of_day
    return 0


def _next_shift_start(machine: MachineSpec, minute: int, start_weekday: int) -> int | None:
    """Next minute this machine may start work, strictly after ``minute``."""
    if not machine.shifts:
        return minute
    for day_offset in range(0, 8):
        day = minute // MINUTES_PER_DAY + day_offset
        weekday = (start_weekday + day) % 7
        for shift in machine.shifts:
            if shift.weekday != weekday:
                continue
            candidate = day * MINUTES_PER_DAY + shift.start_minute
            if candidate > minute:
                return candidate
    return None


def simulate_plant(
    machines: list[MachineSpec],
    jobs: list[JobSpec],
    horizon_days: int,
    *,
    start_weekday: int = 0,
    cycle_minutes: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Run the plant for ``horizon_days`` and summarise what happened.

    Throughput counts only jobs finished inside the horizon; jobs still
    queued or running at the edge are reported separately, never
    silently credited. Utilisation divides busy minutes by staffed
    (shift) minutes, so overrun can push it past 10000 bps -- that is
    the overtime signal, not an arithmetic error.
    """
    v.require_int(horizon_days, "horizon days", 1, MAX_HORIZON_DAYS)
    v.require_int(start_weekday, "start weekday", 0, 6)
    _validate_machines(machines)
    _validate_jobs(jobs)
    cycles = _cycle_table(cycle_minutes)
    horizon = horizon_days * MINUTES_PER_DAY
    specs = {m.code: m for m in sorted(machines, key=lambda m: m.code)}
    resources = {code: Resource(code, 1) for code in specs}
    job_by_code = {job.code: job for job in jobs}
    servable = {
        job.code: any(
            job.program in m.programs and job.load_grams <= m.capacity_grams for m in machines
        )
        for job in jobs
    }

    sim = Simulation()
    queue: list[JobSpec] = []  # FIFO of waiting, servable jobs
    running: dict[str, str] = {}  # job code -> machine code
    started_at: dict[str, int] = {}
    completed: list[dict[str, Any]] = []
    unservable: list[str] = []
    wakeups: set[int] = set()

    def dispatch() -> None:
        for code, machine in specs.items():
            if resources[code].in_use or not _can_start(machine, sim.now, start_weekday):
                continue
            chosen = next(
                (
                    job
                    for job in queue
                    if job.program in machine.programs and job.load_grams <= machine.capacity_grams
                ),
                None,
            )
            if chosen is None:
                continue
            queue.remove(chosen)
            resources[code].acquire(sim.now, chosen.code)
            running[chosen.code] = code
            started_at[chosen.code] = sim.now
            sim.schedule(cycles[chosen.program], "complete", {"job": chosen.code})
        # If work waits only because every eligible machine is
        # off-shift, wake up at the next shift start to retry.
        if queue:
            for machine in specs.values():
                if _can_start(machine, sim.now, start_weekday):
                    continue
                wake = _next_shift_start(machine, sim.now, start_weekday)
                if wake is not None and wake <= horizon and wake not in wakeups:
                    wakeups.add(wake)
                    sim.schedule_at(wake, "wakeup")

    def handle(event: Event) -> None:
        if event.kind == "arrival":
            job = job_by_code[str(event.payload["job"])]
            if servable[job.code]:
                queue.append(job)
            else:
                unservable.append(job.code)
        elif event.kind == "complete":
            job = job_by_code[str(event.payload["job"])]
            machine_code = running.pop(job.code)
            resources[machine_code].release(sim.now, job.code)
            completed.append(
                {
                    "job": job.code,
                    "machine": machine_code,
                    "load_grams": job.load_grams,
                    "wait_minutes": started_at[job.code] - job.arrival_minute,
                    "finished_minute": sim.now,
                    "late_minutes": max(0, sim.now - job.due_minute),
                    "overrun_minutes": _overrun_minutes(
                        specs[machine_code], sim.now, start_weekday
                    ),
                }
            )
        dispatch()

    for job in sorted(jobs, key=lambda j: (j.arrival_minute, j.code)):
        if job.arrival_minute <= horizon:
            sim.schedule_at(job.arrival_minute, "arrival", {"job": job.code})
    sim.run(horizon, handle)
    for resource in resources.values():
        resource.close_out(horizon)

    waits = [int(row["wait_minutes"]) for row in completed]
    late = [row for row in completed if int(row["late_minutes"]) > 0]
    completed_grams = sum(int(row["load_grams"]) for row in completed)
    machine_rows: list[dict[str, Any]] = []
    for code, machine in specs.items():
        staffed = _shift_minutes(machine, horizon_days, start_weekday)
        busy = resources[code].busy_minutes
        done_here = [row for row in completed if row["machine"] == code]
        machine_rows.append(
            {
                "machine": code,
                "capacity_grams": machine.capacity_grams,
                "jobs_completed": len(done_here),
                "grams_completed": sum(int(r["load_grams"]) for r in done_here),
                "busy_minutes": busy,
                "staffed_minutes": staffed,
                # A machine staffed zero minutes in the window (weekend
                # horizon, weekday shifts) has no utilisation to report.
                "utilisation_bps": bps_of(busy, staffed) if staffed else None,
                "overrun_minutes": sum(int(r["overrun_minutes"]) for r in done_here),
                "overrun_jobs": sum(1 for r in done_here if int(r["overrun_minutes"]) > 0),
            }
        )
    ranked = sorted(
        machine_rows,
        key=lambda r: (
            -(int(r["utilisation_bps"]) if r["utilisation_bps"] is not None else -1),
            str(r["machine"]),
        ),
    )
    arrived = len(completed) + len(queue) + len(running) + len(unservable)
    return {
        "horizon_days": horizon_days,
        "start_weekday": start_weekday,
        "jobs_offered": len(jobs),
        "jobs_arrived": arrived,
        "jobs_completed": len(completed),
        "jobs_unfinished": len(queue) + len(running),
        "jobs_queued_at_horizon": len(queue),
        "jobs_running_at_horizon": len(running),
        "jobs_unservable": len(unservable),
        "unservable_jobs": sorted(unservable),
        "completed_grams": completed_grams,
        # grams/day is exactly milli-kg/day, so no float is needed.
        "throughput_milli_kg_per_day": completed_grams // horizon_days,
        "wait_minutes": summary_stats(waits),
        "late_jobs": len(late),
        "late_job_codes": sorted(str(row["job"]) for row in late),
        "max_lateness_minutes": max((int(r["late_minutes"]) for r in late), default=0),
        "overrun_jobs": sum(int(r["overrun_jobs"]) for r in machine_rows),
        "overrun_minutes": sum(int(r["overrun_minutes"]) for r in machine_rows),
        "bottleneck_machine": ranked[0]["machine"] if ranked else None,
        "machines": machine_rows,
    }
