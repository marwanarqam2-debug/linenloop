"""Finishing-line balancing: pure takt and station assignment.

A finishing line (shake, feed, iron, fold, pack, inspect) must turn
out one unit every takt interval -- available minutes divided by
demand -- and no station may carry more standard work than takt or
the line falls behind by that much every cycle. Tasks carry
precedence (you cannot fold before you iron), so assignment is a
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from linenloop.db import Row
from linenloop.errors import ValidationError
from linenloop.production_common import bps_of, ceil_div, div_round
from linenloop.validation import require_code, require_int, require_text

MAX_TASKS = 500
METHODS = ("rpw", "largest", "best")


@dataclass(frozen=True)
class TaskSpec:
    code: str
    name: str
    standard_milli_minutes: int
    predecessors: tuple[str, ...] = ()


def validate_tasks(tasks: Sequence[TaskSpec]) -> tuple[TaskSpec, ...]:
    if not tasks:
        raise ValidationError("a line balance needs at least one task")
    if len(tasks) > MAX_TASKS:
        raise ValidationError(f"a line balance holds at most {MAX_TASKS} tasks")
    codes: set[str] = set()
    for task in tasks:
        require_code(task.code, "task code")
        require_text(task.name, "task name", 100)
        require_int(task.standard_milli_minutes, "standard milli-minutes", 1, 100000000)
        if task.code in codes:
            raise ValidationError(f"task code repeats: {task.code}")
        codes.add(task.code)
    for task in tasks:
        for predecessor in task.predecessors:
            if predecessor == task.code:
                raise ValidationError(f"task {task.code} cannot precede itself")
            if predecessor not in codes:
                raise ValidationError(f"task {task.code} names unknown predecessor {predecessor}")
        if len(set(task.predecessors)) != len(task.predecessors):
            raise ValidationError(f"task {task.code} repeats a predecessor")
    topological_order(tasks)  # raises on a precedence cycle
    return tuple(tasks)


def topological_order(tasks: Sequence[TaskSpec]) -> tuple[TaskSpec, ...]:
    """Deterministic Kahn order; a cycle is named, not looped on."""
    by_code = {task.code: task for task in tasks}
    indegree = {task.code: len(task.predecessors) for task in tasks}
    successors: dict[str, list[str]] = {task.code: [] for task in tasks}
    for task in tasks:
        for predecessor in task.predecessors:
            successors[predecessor].append(task.code)
    ready = sorted(code for code, degree in indegree.items() if degree == 0)
    order: list[TaskSpec] = []
    while ready:
        code = ready.pop(0)
        order.append(by_code[code])
        for successor in sorted(successors[code]):
            indegree[successor] -= 1
            if indegree[successor] == 0:
                ready.append(successor)
        ready.sort()
    if len(order) != len(tasks):
        stuck = sorted(code for code, degree in indegree.items() if degree > 0)
        raise ValidationError(f"precedence cycle involving task(s): {', '.join(stuck)}")
    return tuple(order)


def positional_weights(tasks: Sequence[TaskSpec]) -> dict[str, int]:
    """Own time plus all transitive successors' time, per task."""
    by_code = {task.code: task for task in tasks}
    successors: dict[str, set[str]] = {task.code: set() for task in tasks}
    for task in tasks:
        for predecessor in task.predecessors:
            successors[predecessor].add(task.code)
    weights: dict[str, int] = {}
    for task in reversed(topological_order(tasks)):
        downstream: set[str] = set()
        stack = list(successors[task.code])
        while stack:
            code = stack.pop()
            if code not in downstream:
                downstream.add(code)
                stack.extend(successors[code])
        weights[task.code] = task.standard_milli_minutes + sum(
            by_code[code].standard_milli_minutes for code in downstream
        )
    return weights


def takt_milli_minutes(available_minutes: int, demand_units: int) -> int:
    """Milli-minutes available per unit demanded."""
    require_int(available_minutes, "available minutes", 1, 1000000)
    require_int(demand_units, "demand units", 1, 100000000)
    return div_round(available_minutes * 1000, demand_units)


def _assign(
    tasks: tuple[TaskSpec, ...], takt_milli: int, priority: dict[str, int]
) -> list[list[TaskSpec]]:
    assigned: set[str] = set()
    stations: list[list[TaskSpec]] = []
    remaining = {task.code: task for task in tasks}
    while remaining:
        station: list[TaskSpec] = []
        load = 0
        while True:
            eligible = [
                task
                for task in remaining.values()
                if all(p in assigned or p in {t.code for t in station} for p in task.predecessors)
            ]
            if not eligible:
                break  # cycle already refused in validation
            fitting = [t for t in eligible if load + t.standard_milli_minutes <= takt_milli]
            if fitting:
                chosen = max(fitting, key=lambda t: (priority[t.code], t.code))
            elif not station:
                # Nothing fits an empty station: the highest-priority
                # eligible task goes in alone and overloads it.
                chosen = max(eligible, key=lambda t: (priority[t.code], t.code))
            else:
                break
            station.append(chosen)
            load += chosen.standard_milli_minutes
            del remaining[chosen.code]
            if load > takt_milli:
                break
        if not station:  # pragma: no cover - validation prevents this
            raise ValidationError("no task is eligible for the next station")
        assigned.update(task.code for task in station)
        stations.append(station)
    return stations


def balance(tasks: Sequence[TaskSpec], takt_milli: int, method: str = "best") -> Row:
    """Assign tasks to stations against takt; report the balance quality."""
    checked = validate_tasks(tasks)
    require_int(takt_milli, "takt milli-minutes", 1, 100000000)
    if method not in METHODS:
        raise ValidationError(f"method must be one of {', '.join(METHODS)}: {method!r}")
    weights = positional_weights(checked)
    priorities = {
        "rpw": weights,
        "largest": {task.code: task.standard_milli_minutes for task in checked},
    }
    attempts = []
    for name in ("rpw", "largest") if method == "best" else (method,):
        stations = _assign(checked, takt_milli, priorities[name])
        loads = [sum(t.standard_milli_minutes for t in station) for station in stations]
        attempts.append((len(stations), -min(loads), name, stations, loads))
    attempts.sort(key=lambda item: (item[0], item[1], item[2]))
    _, _, chosen_method, stations, loads = attempts[0]
    total_work = sum(task.standard_milli_minutes for task in checked)
    bottleneck_load = max(loads)
    station_rows: list[Row] = []
    assignments: list[Row] = []
    for number, (station, load) in enumerate(zip(stations, loads, strict=True), start=1):
        station_rows.append(
            {
                "station": number,
                "tasks": [task.code for task in station],
                "load_milli_minutes": load,
                "idle_milli_minutes": max(0, takt_milli - load),
                "overload_milli_minutes": max(0, load - takt_milli),
                "utilisation_bps": bps_of(load, takt_milli),
            }
        )
        for position, task in enumerate(station, start=1):
            assignments.append(
                {"task_code": task.code, "station_number": number, "position": position}
            )
    overloaded = [task.code for task in checked if task.standard_milli_minutes > takt_milli]
    smoothness = round(math.sqrt(sum((bottleneck_load - load) ** 2 for load in loads)))
    return {
        "method": chosen_method,
        "takt_milli_minutes": takt_milli,
        "task_count": len(checked),
        "total_work_milli_minutes": total_work,
        "theoretical_stations": ceil_div(total_work, takt_milli),
        "stations_used": len(stations),
        "balance_efficiency_bps": bps_of(total_work, len(stations) * takt_milli),
        "idle_milli_minutes": sum(max(0, takt_milli - load) for load in loads),
        "bottleneck_station": loads.index(bottleneck_load) + 1,
        "bottleneck_load_milli_minutes": bottleneck_load,
        "smoothness_milli_minutes": smoothness,
        "overloaded_tasks": overloaded,
        "feasible": not overloaded,
        "stations": station_rows,
        "assignments": assignments,
        "positional_weights": weights,
    }


def what_if_demand(
    tasks: Sequence[TaskSpec],
    available_minutes: int,
    demands: Sequence[int],
    method: str = "best",
) -> list[Row]:
    """Balance quality across demand levels at fixed available time."""
    if not demands:
        raise ValidationError("what-if needs at least one demand level")
    rows: list[Row] = []
    for demand in demands:
        takt = takt_milli_minutes(available_minutes, demand)
        result = balance(tasks, takt, method)
        rows.append(
            {
                "demand_units": demand,
                "available_minutes": available_minutes,
                "takt_milli_minutes": takt,
                "stations_used": result["stations_used"],
                "theoretical_stations": result["theoretical_stations"],
                "balance_efficiency_bps": result["balance_efficiency_bps"],
                "idle_milli_minutes": result["idle_milli_minutes"],
                "feasible": result["feasible"],
                "overloaded_tasks": result["overloaded_tasks"],
            }
        )
    return rows
