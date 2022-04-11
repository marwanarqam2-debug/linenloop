"""Wash scheduling: pure derivation, no persistence.

Given queued wash jobs, the machines that can run them, each machine's
working windows and blackouts, and a due time per job (derived from the
delivery commitments the clean stock is promised to), produce a feasible
sequence per machine. The algorithm is deliberately explainable rather
than optimal: jobs are taken in due-time order (heaviest first on ties,
so big loads are not squeezed at the end) and each is placed on the
eligible machine where it finishes earliest, honouring program
changeover time between consecutive batches. Infeasible jobs are
reported with the reason, never silently dropped or double-booked.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS

# Base cycle minutes per program at a nominal load, plus minutes per
# 10 kg: thermal disinfection holds temperature, delicates run long and
# gentle, whites run hot and fast.
PROGRAM_BASE_MINUTES: dict[str, int] = {
    "standard": 45,
    "whites_hot": 40,
    "colours": 50,
    "delicate": 70,
    "thermal_disinfect": 75,
}
MINUTES_PER_10KG = 4

# Changeover minutes between programs on one machine: rinsing dye out of
# a drum, cooling after thermal work, heating up for it. Same-program
# batches run back to back with no changeover, which is exactly the
# grouping the scheduler should discover on its own.
_CHANGEOVER: dict[tuple[str, str], int] = {
    ("whites_hot", "colours"): 10,
    ("colours", "whites_hot"): 15,
    ("thermal_disinfect", "delicate"): 20,
    ("delicate", "thermal_disinfect"): 15,
    ("thermal_disinfect", "colours"): 10,
    ("colours", "delicate"): 10,
}
DEFAULT_CHANGEOVER_MINUTES = 5


def changeover_minutes(previous: str, following: str) -> int:
    if previous == following:
        return 0
    return _CHANGEOVER.get((previous, following), DEFAULT_CHANGEOVER_MINUTES)


def job_duration_minutes(program: str, load_grams: int) -> int:
    if program not in PROGRAM_BASE_MINUTES:
        raise ValidationError(f"unknown wash program: {program!r}")
    if load_grams < 0:
        raise ValidationError("load grams must not be negative")
    return PROGRAM_BASE_MINUTES[program] + (load_grams // 10000) * MINUTES_PER_10KG


@dataclass(frozen=True)
class WashJob:
    code: str
    program: str
    load_grams: int
    due_at: datetime
    pieces: int = 0
    plant_code: str | None = None

    @property
    def duration_minutes(self) -> int:
        return job_duration_minutes(self.program, self.load_grams)


@dataclass(frozen=True)
class MachineWindow:
    """One machine's availability: weekly shifts minus blackout spans."""

    code: str
    programs: tuple[str, ...]
    capacity_grams: int
    # weekday (0=Mon) -> (start, end) wall-clock shift; absent = closed.
    shifts: dict[int, tuple[time, time]] = field(default_factory=dict)
    blackouts: tuple[tuple[datetime, datetime], ...] = ()
    plant_code: str | None = None

    def can_run(self, job: WashJob) -> bool:
        if job.program not in self.programs:
            return False
        if job.load_grams > self.capacity_grams:
            return False
        return (
            self.plant_code is None or job.plant_code is None or self.plant_code == job.plant_code
        )


@dataclass(frozen=True)
class Assignment:
    job_code: str
    machine_code: str
    starts_at: datetime
    ends_at: datetime
    changeover_minutes: int
    due_at: datetime

    @property
    def late_minutes(self) -> int:
        return max(0, int((self.ends_at - self.due_at).total_seconds() // 60))


@dataclass(frozen=True)
class Unscheduled:
    job_code: str
    reason: str


@dataclass(frozen=True)
class Schedule:
    assignments: tuple[Assignment, ...]
    unscheduled: tuple[Unscheduled, ...]
    horizon_start: datetime
    horizon_end: datetime

    @property
    def late_jobs(self) -> tuple[Assignment, ...]:
        return tuple(a for a in self.assignments if a.late_minutes > 0)

    @property
    def makespan_minutes(self) -> int:
        if not self.assignments:
            return 0
        span = max(a.ends_at for a in self.assignments) - self.horizon_start
        return int(span.total_seconds() // 60)

    def machine_minutes(self, machine_code: str) -> int:
        total = 0
        for assignment in self.assignments:
            if assignment.machine_code == machine_code:
                total += int((assignment.ends_at - assignment.starts_at).total_seconds() // 60)
                total += assignment.changeover_minutes
        return total

    def utilisation_bps(self, machine_code: str) -> int | None:
        """Busy share of the horizon; ``None`` for an empty horizon."""
        horizon = int((self.horizon_end - self.horizon_start).total_seconds() // 60)
        if horizon <= 0:
            return None
        return self.machine_minutes(machine_code) * 10000 // horizon


def _next_shift_start(machine: MachineWindow, moment: datetime) -> datetime | None:
    """First shift start at or after ``moment`` within a week, or None."""
    if not machine.shifts:
        return moment  # no calendar recorded: always available
    for offset in range(8):
        day = (moment + timedelta(days=offset)).date()
        shift = machine.shifts.get(day.weekday())
        if shift is None:
            continue
        start = datetime.combine(day, shift[0], tzinfo=moment.tzinfo)
        end = datetime.combine(day, shift[1], tzinfo=moment.tzinfo)
        if moment < end:
            return max(moment, start)
    return None


def _shift_end(machine: MachineWindow, moment: datetime) -> datetime | None:
    if not machine.shifts:
        return None
    shift = machine.shifts.get(moment.weekday())
    if shift is None:
        return None
    return datetime.combine(moment.date(), shift[1], tzinfo=moment.tzinfo)


def _earliest_slot(
    machine: MachineWindow,
    ready_at: datetime,
    duration: timedelta,
    horizon_end: datetime,
) -> datetime | None:
    """Earliest start >= ready_at fitting shift, blackouts and horizon.

    A job never straddles a shift end or a blackout: laundry left wet in
    a drum overnight is a quality defect, not a scheduling optimisation.
    """
    cursor = ready_at
    for _ in range(64):  # bounded search; each pass jumps past one obstacle
        start = _next_shift_start(machine, cursor)
        if start is None or start + duration > horizon_end:
            return None
        end_of_shift = _shift_end(machine, start)
        if end_of_shift is not None and start + duration > end_of_shift:
            cursor = end_of_shift
            continue
        clash = next(
            (span for span in machine.blackouts if start < span[1] and start + duration > span[0]),
            None,
        )
        if clash is not None:
            cursor = clash[1]
            continue
        return start
    return None


def schedule_jobs(
    jobs: list[WashJob],
    machines: list[MachineWindow],
    horizon_start: datetime,
    horizon_end: datetime,
) -> Schedule:
    """Place every job on its earliest-finishing eligible machine."""
    if horizon_end <= horizon_start:
        raise ValidationError("schedule horizon must end after it starts")
    codes = [job.code for job in jobs]
    if len(set(codes)) != len(codes):
        raise ValidationError("wash job codes must be unique")
    for job in jobs:
        if job.program not in WASH_PROGRAMS:
            raise ValidationError(f"job {job.code}: unknown wash program {job.program!r}")
    ordered = sorted(jobs, key=lambda job: (job.due_at, -job.load_grams, job.code))
    # Per-machine state: when it frees up and what ran last (changeover).
    free_at: dict[str, datetime] = {machine.code: horizon_start for machine in machines}
    last_program: dict[str, str | None] = {machine.code: None for machine in machines}
    assignments: list[Assignment] = []
    unscheduled: list[Unscheduled] = []
    for job in ordered:
        eligible = [machine for machine in machines if machine.can_run(job)]
        if not eligible:
            unscheduled.append(
                Unscheduled(job.code, f"no machine runs {job.program} at {job.load_grams}g")
            )
            continue
        best: tuple[datetime, str, datetime, int] | None = None
        for machine in eligible:
            previous = last_program[machine.code]
            changeover = changeover_minutes(previous, job.program) if previous else 0
            ready = free_at[machine.code] + timedelta(minutes=changeover)
            start = _earliest_slot(
                machine, ready, timedelta(minutes=job.duration_minutes), horizon_end
            )
            if start is None:
                continue
            finish = start + timedelta(minutes=job.duration_minutes)
            candidate = (finish, machine.code, start, changeover)
            if best is None or candidate < best:
                best = candidate
        if best is None:
            unscheduled.append(Unscheduled(job.code, "no slot inside the horizon"))
            continue
        finish, machine_code, start, changeover = best
        assignments.append(
            Assignment(job.code, machine_code, start, finish, changeover, job.due_at)
        )
        free_at[machine_code] = finish
        last_program[machine_code] = job.program
    assignments.sort(key=lambda a: (a.machine_code, a.starts_at, a.job_code))
    return Schedule(tuple(assignments), tuple(unscheduled), horizon_start, horizon_end)


def sequence_cost(assignments: list[Assignment]) -> dict[str, int]:
    """Changeover and lateness totals for comparing two schedules."""
    return {
        "jobs": len(assignments),
        "changeover_minutes": sum(a.changeover_minutes for a in assignments),
        "late_jobs": sum(1 for a in assignments if a.late_minutes > 0),
        "late_minutes": sum(a.late_minutes for a in assignments),
    }
