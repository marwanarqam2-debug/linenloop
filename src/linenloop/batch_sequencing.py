"""Batch sequencing with sequence-dependent changeovers: pure optimiser.

Washroom order matters because the setup between two batches depends
on both of them: whites after infectious need a rinse-down, delicates
after thermal disinfection need a cool-down, and grouping like with
like avoids paying either. The changeover matrix is keyed by
``(programme, soil class)`` pairs; stored rules override the default
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from linenloop.db import Row
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.production_common import SOIL_CLASSES, SOIL_RANK, bps_of
from linenloop.validation import require_choice, require_code, require_int

State = tuple[str, str]  # (programme, soil class)
Matrix = Mapping[tuple[State, State], int]
MAX_JOBS = 200
# Local search is O(n^2) moves each costing an O(n) evaluation; the
# budget keeps a 200-job plan interactive while small plans converge.
_MAX_EVALUATIONS = 60000


@dataclass(frozen=True)
class SeqJob:
    code: str
    program: str
    soil_class: str
    processing_minutes: int
    due_offset_minutes: int | None = None
    release_offset_minutes: int = 0
    weight: int = 1

    @property
    def state(self) -> State:
        return (self.program, self.soil_class)


def validate_jobs(jobs: Sequence[SeqJob]) -> tuple[SeqJob, ...]:
    if not jobs:
        raise ValidationError("a sequence needs at least one job")
    if len(jobs) > MAX_JOBS:
        raise ValidationError(f"a sequence holds at most {MAX_JOBS} jobs: {len(jobs)}")
    seen: set[str] = set()
    for job in jobs:
        require_code(job.code, "job code")
        if job.code in seen:
            raise ValidationError(f"job code repeats: {job.code}")
        seen.add(job.code)
        require_choice(job.program, WASH_PROGRAMS, "wash program")
        require_choice(job.soil_class, SOIL_CLASSES, "soil class")
        require_int(job.processing_minutes, "processing minutes", 1, 10080)
        require_int(job.release_offset_minutes, "release offset minutes", 0, 100000)
        require_int(job.weight, "job weight", 1, 100)
        if job.due_offset_minutes is not None:
            require_int(job.due_offset_minutes, "due offset minutes", 0, 1000000)
    return tuple(jobs)


def validate_state(state: State, field: str = "state") -> State:
    program, soil = state
    require_choice(program, WASH_PROGRAMS, f"{field} program")
    require_choice(soil, SOIL_CLASSES, f"{field} soil class")
    return state


def default_changeover(from_state: State, to_state: State) -> int:
    """Default setup minutes between two programme/soil states."""
    if from_state == to_state:
        return 0
    from_program, from_soil = from_state
    to_program, to_soil = to_state
    minutes = 0 if from_program == to_program else 8
    drop = SOIL_RANK[from_soil] - SOIL_RANK[to_soil]
    if drop > 0:
        minutes += 12 * drop
    elif drop < 0:
        minutes += 2 * (-drop)
    if to_program == "thermal_disinfect" and from_program != "thermal_disinfect":
        minutes += 7
    if from_program == "thermal_disinfect" and to_program == "delicate":
        minutes += 15
    return minutes


def changeover_minutes(matrix: Matrix, from_state: State, to_state: State) -> int:
    """Matrix lookup with the default matrix as fallback."""
    if from_state == to_state and (from_state, to_state) not in matrix:
        return 0
    return int(matrix.get((from_state, to_state), default_changeover(from_state, to_state)))


def evaluate(
    order: Sequence[SeqJob],
    matrix: Matrix | None = None,
    start_state: State | None = None,
    tardiness_weight: int = 1,
) -> Row:
    """Schedule one order from offset 0 and total it."""
    rules: Matrix = matrix or {}
    require_int(tardiness_weight, "tardiness weight", 0, 1000)
    if start_state is not None:
        validate_state(start_state, "start")
    clock = 0
    previous = start_state
    rows: list[Row] = []
    total_setup = total_processing = total_idle = 0
    total_tardiness = late = 0
    for position, job in enumerate(order, start=1):
        setup = changeover_minutes(rules, previous, job.state) if previous else 0
        start = max(clock + setup, job.release_offset_minutes)
        idle = start - (clock + setup)
        finish = start + job.processing_minutes
        tardiness = 0
        if job.due_offset_minutes is not None and finish > job.due_offset_minutes:
            tardiness = (finish - job.due_offset_minutes) * job.weight
            late += 1
        rows.append(
            {
                "position": position,
                "batch_code": job.code,
                "program": job.program,
                "soil_class": job.soil_class,
                "setup_minutes": setup,
                "processing_minutes": job.processing_minutes,
                "start_offset_minutes": start,
                "finish_offset_minutes": finish,
                "due_offset_minutes": job.due_offset_minutes,
                "tardiness_minutes": tardiness,
            }
        )
        total_setup += setup
        total_processing += job.processing_minutes
        total_idle += idle
        total_tardiness += tardiness
        clock = finish
        previous = job.state
    return {
        "order": [job.code for job in order],
        "lines": rows,
        "makespan_minutes": clock,
        "changeover_minutes": total_setup,
        "processing_minutes": total_processing,
        "idle_minutes": total_idle,
        "tardiness_minutes": total_tardiness,
        "late_jobs": late,
        "objective_minutes": clock + tardiness_weight * total_tardiness,
    }


def _objective(
    order: Sequence[SeqJob], matrix: Matrix, start_state: State | None, weight: int
) -> int:
    return int(evaluate(order, matrix, start_state, weight)["objective_minutes"])


def nearest_neighbour(
    jobs: Sequence[SeqJob],
    matrix: Matrix | None = None,
    start_state: State | None = None,
    first_code: str | None = None,
) -> tuple[SeqJob, ...]:
    """Greedy cheapest-changeover-next order (due time breaks ties)."""
    rules: Matrix = matrix or {}
    remaining = list(jobs)
    order: list[SeqJob] = []
    previous = start_state
    if first_code is not None:
        first = next((j for j in remaining if j.code == first_code), None)
        if first is None:
            raise ValidationError(f"no such job in sequence: {first_code}")
        order.append(first)
        remaining.remove(first)
        previous = first.state
    while remaining:
        current = previous

        def key(job: SeqJob, current: State | None = current) -> tuple[int, int, str]:
            setup = changeover_minutes(rules, current, job.state) if current else 0
            due = job.due_offset_minutes if job.due_offset_minutes is not None else 10**9
            return (setup, due, job.code)

        nxt = min(remaining, key=key)
        order.append(nxt)
        remaining.remove(nxt)
        previous = nxt.state
    return tuple(order)


def _local_search(
    order: tuple[SeqJob, ...],
    matrix: Matrix,
    start_state: State | None,
    weight: int,
    budget: list[int],
) -> tuple[SeqJob, ...]:
    """2-opt + relocate + swap hill-climbing; only improvements stick."""
    best = list(order)
    best_objective = _objective(best, matrix, start_state, weight)
    improved = True
    while improved and budget[0] > 0:
        improved = False
        n = len(best)
        moves: list[list[SeqJob]] = []
        for i in range(n):
            for j in range(i + 1, n):
                reversed_segment = best[:i] + best[i : j + 1][::-1] + best[j + 1 :]
                moves.append(reversed_segment)
                swapped = list(best)
                swapped[i], swapped[j] = swapped[j], swapped[i]
                moves.append(swapped)
        for i in range(n):
            rest = best[:i] + best[i + 1 :]
            for j in range(n):
                if j != i:
                    moves.append([*rest[:j], best[i], *rest[j:]])
        for candidate in moves:
            if budget[0] <= 0:
                break
            budget[0] -= 1
            objective = _objective(candidate, matrix, start_state, weight)
            if objective < best_objective:
                best, best_objective = candidate, objective
                improved = True
                break
    return tuple(best)


def optimise(
    jobs: Sequence[SeqJob],
    matrix: Matrix | None = None,
    start_state: State | None = None,
    tardiness_weight: int = 1,
) -> Row:
    """Best order found, with the FIFO baseline it is judged against."""
    checked = validate_jobs(jobs)
    rules: Matrix = matrix or {}
    for (from_state, to_state), minutes in rules.items():
        validate_state(from_state, "changeover from")
        validate_state(to_state, "changeover to")
        require_int(minutes, "changeover minutes", 0, 10080)
    fifo = evaluate(checked, rules, start_state, tardiness_weight)
    if len(checked) <= 8:
        # Small sets are solved exactly; heuristics only earn their
        # keep where enumeration stops being cheap.
        best_order = min(
            itertools.permutations(checked),
            key=lambda order: (
                _objective(order, rules, start_state, tardiness_weight),
                tuple(job.code for job in order),
            ),
        )
        return _result(best_order, "exact", fifo, rules, start_state, tardiness_weight)
    candidates: list[tuple[str, tuple[SeqJob, ...]]] = [("fifo", checked)]
    candidates.append(
        (
            "earliest_due",
            tuple(
                sorted(
                    checked,
                    key=lambda j: (
                        j.due_offset_minutes if j.due_offset_minutes is not None else 10**9,
                        j.code,
                    ),
                )
            ),
        )
    )
    candidates.append(
        (
            "grouped",
            tuple(sorted(checked, key=lambda j: (j.program, SOIL_RANK[j.soil_class], j.code))),
        )
    )
    starts = checked if len(checked) <= 24 else checked[:12]
    for job in starts:
        candidates.append(
            (
                "nearest_neighbour",
                nearest_neighbour(checked, rules, start_state, job.code),
            )
        )
    budget = [_MAX_EVALUATIONS]
    scored = sorted(
        candidates,
        key=lambda item: _objective(item[1], rules, start_state, tardiness_weight),
    )
    best_method, best_order = scored[0]
    best_objective = _objective(best_order, rules, start_state, tardiness_weight)
    # Improve the three most promising distinct candidates; FIFO is
    # always among the fallbacks, which is what bounds the result.
    seen: set[tuple[str, ...]] = set()
    for method, candidate in scored[:6]:
        key = tuple(job.code for job in candidate)
        if key in seen:
            continue
        seen.add(key)
        improved = _local_search(candidate, rules, start_state, tardiness_weight, budget)
        objective = _objective(improved, rules, start_state, tardiness_weight)
        if objective < best_objective:
            best_method, best_order, best_objective = (
                method + "+local_search",
                improved,
                objective,
            )
        if len(seen) >= 3:
            break
    return _result(best_order, best_method, fifo, rules, start_state, tardiness_weight)


def _result(
    best_order: tuple[SeqJob, ...],
    best_method: str,
    fifo: Row,
    rules: Matrix,
    start_state: State | None,
    tardiness_weight: int,
) -> Row:
    result = evaluate(best_order, rules, start_state, tardiness_weight)
    result["method"] = best_method
    result["fifo"] = {
        key: fifo[key]
        for key in (
            "order",
            "makespan_minutes",
            "changeover_minutes",
            "idle_minutes",
            "tardiness_minutes",
            "late_jobs",
            "objective_minutes",
        )
    }
    result["saving_minutes"] = int(fifo["objective_minutes"]) - int(result["objective_minutes"])
    result["changeover_saving_minutes"] = int(fifo["changeover_minutes"]) - int(
        result["changeover_minutes"]
    )
    result["improvement_bps"] = bps_of(
        int(result["saving_minutes"]), int(fifo["objective_minutes"])
    )
    return result
