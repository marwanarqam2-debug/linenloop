"""Shift-pattern optimisation: coverage, fatigue and fairness.

A run asks which active pattern, staffed by a team spread over
the pattern's rotation offsets, best covers a stated daily
demand for early, late and night shifts over a horizon. For each
candidate pattern the offset distribution is searched: exactly,
by enumerating every composition of the team over the offsets,
when that space is small; otherwise by deterministic local
search from the even distribution, moving one worker at a time
while the objective improves. The objective is stated and
lexicographic in effect: coverage shortfall dominates, then
surplus staffing, then the variance of nights and of weekend
work across the team (fairness), then the pattern's fatigue
points. A candidate is feasible only with zero shortfall, no
rule violations, and fatigue within the run's cap. Adopting the
winning pattern is a second-person act. This chooses the
template; rostering still assigns named staff to shifts.
"""

from __future__ import annotations

from collections.abc import Iterator
from math import comb

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.people2_common import (
    insert_child_row,
    parse_int_list,
    require_count,
    stamp,
    variance_milli,
)
from linenloop.people2_patterns import Slot, get_pattern, pattern_slots
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
)

EXACT_LIMIT = 60000
_SELECT = (
    "SELECT x.*, p.code AS best_pattern_code FROM people2_optimisation_runs x"
    " LEFT JOIN people2_shift_patterns p ON p.id = x.best_pattern_id"
)


def _coverage(slots: list[Slot], offsets: list[int], horizon: int) -> list[dict[str, int]]:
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


def _worker_loads(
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


def _score(
    slots: list[Slot],
    offsets: list[int],
    horizon: int,
    anchor: int,
    demand: dict[str, int],
    fatigue: int,
) -> Row:
    shortfall = surplus = 0
    for day in _coverage(slots, offsets, horizon):
        for kind, wanted in demand.items():
            shortfall += max(0, wanted - day[kind])
            surplus += max(0, day[kind] - wanted)
    nights, weekends = _worker_loads(slots, offsets, horizon, anchor)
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


def _compositions(team: int, parts: int) -> Iterator[list[int]]:
    if parts == 1:
        yield [team]
        return
    for first in range(team + 1):
        for rest in _compositions(team - first, parts - 1):
            yield [first, *rest]


def _search(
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
        for offsets in _compositions(team, cycle):
            scored = _score(slots, offsets, horizon, anchor, demand, fatigue)
            if best is None or int(scored["objective_score"]) < int(best["objective_score"]):
                best = scored
        if best is None:  # pragma: no cover - team >= 1 always yields a composition
            raise ValidationError("no offset distribution exists")
        return "exact", best
    offsets = [team // cycle + (1 if i < team % cycle else 0) for i in range(cycle)]
    best = _score(slots, offsets, horizon, anchor, demand, fatigue)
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
                scored = _score(slots, trial, horizon, anchor, demand, fatigue)
                if int(scored["objective_score"]) < int(best["objective_score"]) and (
                    improved is None
                    or int(scored["objective_score"]) < int(improved[1]["objective_score"])
                ):
                    improved = (trial, scored)
        if improved is None:
            break
        offsets, best = improved
    return "local_search", best


@mutation
def run_optimisation(
    db: Database,
    actor: str,
    code: str,
    name: str,
    horizon_days: int,
    team_size: int,
    demand_early: int = 0,
    demand_late: int = 0,
    demand_night: int = 0,
    max_fatigue_points: int = 100000,
    pattern_codes: str = "",
) -> Row:
    horizon = require_count(horizon_days, "horizon days", 1, 366)
    team = require_count(team_size, "team size", 1, 500)
    demand = {
        "early": require_count(demand_early, "demand early", 0, 500),
        "late": require_count(demand_late, "demand late", 0, 500),
        "night": require_count(demand_night, "demand night", 0, 500),
    }
    if not any(demand.values()):
        raise ValidationError("an optimisation run needs some daily demand")
    fatigue_cap = require_count(max_fatigue_points, "max fatigue points", 0, 1000000)
    if pattern_codes.strip():
        patterns = [get_pattern(db, part.strip()) for part in pattern_codes.split(",")]
    else:
        patterns = db.query(
            "SELECT * FROM people2_shift_patterns WHERE status = 'active' ORDER BY code"
        )
    if not patterns:
        raise ConflictError("no active shift patterns to optimise over")
    run_id = create_coded(
        db,
        actor,
        "people2_optimisation_runs",
        "people2_optimisation_run",
        "optimisation run",
        {
            "code": v.require_code(code, "optimisation run code"),
            "name": v.require_text(name, "run name"),
            "horizon_days": horizon,
            "team_size": team,
            "demand_early": demand["early"],
            "demand_late": demand["late"],
            "demand_night": demand["night"],
            "max_fatigue_points": fatigue_cap,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    candidates: list[Row] = []
    for pattern in patterns:
        slots = pattern_slots(db, int(pattern["id"]))
        method, scored = _search(
            slots,
            team,
            horizon,
            int(pattern["anchor_weekday"]),
            demand,
            int(pattern["fatigue_points"]),
        )
        feasible = (
            int(scored["shortfall_slots"]) == 0
            and int(pattern["violation_count"]) == 0
            and int(pattern["fatigue_points"]) <= fatigue_cap
            and pattern["status"] == "active"
        )
        insert_child_row(
            db,
            "people2_optimisation_candidates",
            {
                "run_id": run_id,
                "pattern_id": int(pattern["id"]),
                "method": method,
                "feasible": 1 if feasible else 0,
                "shortfall_slots": int(scored["shortfall_slots"]),
                "surplus_slots": int(scored["surplus_slots"]),
                "night_variance_milli": int(scored["night_variance_milli"]),
                "weekend_variance_milli": int(scored["weekend_variance_milli"]),
                "fatigue_points": int(pattern["fatigue_points"]),
                "objective_score": int(scored["objective_score"]),
                "offsets": str(scored["offsets"]),
            },
        )
        candidates.append(
            {
                **scored,
                "pattern_id": int(pattern["id"]),
                "pattern_code": pattern["code"],
                "method": method,
                "feasible": 1 if feasible else 0,
            }
        )
    candidates.sort(key=lambda c: (int(c["objective_score"]), str(c["pattern_code"])))
    best = candidates[0]
    db.execute(
        "UPDATE people2_optimisation_runs SET method = ?, best_pattern_id = ?,"
        " feasible = ?, shortfall_slots = ?, surplus_slots = ?,"
        " objective_score = ?, status = 'completed' WHERE id = ?",
        (
            best["method"],
            best["pattern_id"],
            best["feasible"],
            best["shortfall_slots"],
            best["surplus_slots"],
            best["objective_score"],
            run_id,
        ),
    )
    return optimisation_detail(db, code)


def get_run(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "optimisation run")


def list_runs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, ("draft", "completed", "adopted"))
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))


def optimisation_detail(db: Database, code: str) -> Row:
    run = get_run(db, code)
    candidates = db.query(
        "SELECT c.*, p.code AS pattern_code FROM people2_optimisation_candidates c"
        " JOIN people2_shift_patterns p ON p.id = c.pattern_id"
        " WHERE c.run_id = ? ORDER BY c.objective_score, p.code",
        (run["id"],),
    )
    for candidate in candidates:
        candidate["offset_counts"] = parse_int_list(str(candidate["offsets"]), "offsets")
    return {**run, "candidates": candidates}


@mutation
def adopt_run(db: Database, actor: str, code: str, on: str) -> Row:
    run = get_run(db, code)
    if run["status"] != "completed":
        raise ConflictError(f"optimisation run {code} is {run['status']}, not completed")
    if not run["feasible"]:
        raise ConflictError(
            f"optimisation run {code} found no feasible pattern"
            f" (shortfall {run['shortfall_slots']} slots)"
        )
    require_second_person(actor, str(run["created_by"]), "adopting an optimisation run")
    day = v.parse_date(on, "adopted on")
    move_status(
        db,
        actor,
        "people2_optimisation_runs",
        "people2_optimisation_run",
        "optimisation run",
        run,
        "adopted",
        {"draft": ("completed",), "completed": ("adopted",), "adopted": ()},
        extra={"adopted_by": actor, "adopted_on": day.isoformat()},
    )
    return get_run(db, code)
