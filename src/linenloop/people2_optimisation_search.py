"""Shift-pattern offset search: exact enumeration or local search.

Split from people2_optimisation: the pure search over rotation
offset distributions, with no database access. Coverage shortfall
dominates the objective, then surplus staffing, then variance of
nights and weekend work (fairness), then fatigue points. Exact
enumeration of every composition while that space is small;
otherwise deterministic local search from the even distribution,
moving one worker at a time while the objective improves."""

from __future__ import annotations

from collections.abc import Iterator
from math import comb

from linenloop.db import Row
from linenloop.errors import ValidationError
from linenloop.people2_common import variance_milli
from linenloop.people2_patterns import Slot

EXACT_LIMIT = 60000


def coverage(slots: list[Slot], offsets: list[int], horizon: int) -> list[dict[str, int]]:
    cycle = len(slots)
    days: list[dict[str, int]] = [{"early": 0, "late": 0, "night": 0} for _ in range(horizon)]
    for offset, count in enumerate(offsets):
        if not count:
            continue
        for day in range(horizon):
            kind = slots[(day + offset) % cycle][0]
            if kind != "rest":
                days[day][kind] += count
    return days


def worker_loads(
    slots: list[Slot], offsets: list[int], horizon: int, anchor: int
) -> tuple[list[int], list[int]]:
    cycle = len(slots)
    nights: list[int] = []
    weekends: list[int] = []
    for offset, count in enumerate(offsets):
        if not count:
            continue
        night_count = sum(
            1 for day in range(horizon) if slots[(day + offset) % cycle][0] == "night"
        )
        weekend_count = sum(
            1
            for day in range(horizon)
            if slots[(day + offset) % cycle][0] != "rest" and (anchor + day) % 7 >= 5
        )
        nights.extend([night_count] * count)
        weekends.extend([weekend_count] * count)
    return nights, weekends


def score_offsets(
    slots: list[Slot],
    offsets: list[int],
    horizon: int,
    anchor: int,
    demand: dict[str, int],
    fatigue: int,
) -> Row:
    shortfall = surplus = 0
    for day in coverage(slots, offsets, horizon):
        for kind, wanted in demand.items():
            shortfall += max(0, wanted - day[kind])
            surplus += max(0, day[kind] - wanted)
    nights, weekends = worker_loads(slots, offsets, horizon, anchor)
    night_var = variance_milli(nights)
    weekend_var = variance_milli(weekends)
    objective = shortfall * 100000 + surplus * 1000 + night_var // 10 + weekend_var // 10 + fatigue
    return {
        "shortfall_slots": shortfall,
        "surplus_slots": surplus,
        "night_variance_milli": night_var,
        "weekend_variance_milli": weekend_var,
        "objective_score": objective,
        "offsets": ",".join(str(count) for count in offsets),
    }


def compositions(team: int, parts: int) -> Iterator[list[int]]:
    if parts == 1:
        yield [team]
        return
    for first in range(team + 1):
        for rest in compositions(team - first, parts - 1):
            yield [first, *rest]


def search_offsets(
    slots: list[Slot],
    team: int,
    horizon: int,
    anchor: int,
    demand: dict[str, int],
    fatigue: int,
) -> tuple[str, Row]:
    cycle = len(slots)
    if comb(team + cycle - 1, cycle - 1) <= EXACT_LIMIT:
        best: Row | None = None
        for offsets in compositions(team, cycle):
            scored = score_offsets(slots, offsets, horizon, anchor, demand, fatigue)
            if best is None or int(scored["objective_score"]) < int(best["objective_score"]):
                best = scored
        if best is None:  # pragma: no cover - team >= 1 always yields a composition
            raise ValidationError("no offset distribution exists")
        return "exact", best
    offsets = [team // cycle + (1 if i < team % cycle else 0) for i in range(cycle)]
    best = score_offsets(slots, offsets, horizon, anchor, demand, fatigue)
    for _ in range(200):
        improved: tuple[list[int], Row] | None = None
        for source in range(cycle):
            if offsets[source] == 0:
                continue
            for target in range(cycle):
                if target == source:
                    continue
                trial = list(offsets)
                trial[source] -= 1
                trial[target] += 1
                scored = score_offsets(slots, trial, horizon, anchor, demand, fatigue)
                if int(scored["objective_score"]) < int(best["objective_score"]) and (
                    improved is None
                    or int(scored["objective_score"]) < int(improved[1]["objective_score"])
                ):
                    improved = (trial, scored)
        if improved is None:
            break
        offsets, best = improved
    return "local_search", best
