"""Load shifting: move wash jobs into cheap tariff bands.

Each job is a constant-power block that may start on a slot boundary
between its earliest start and latest finish. The objective is exact:
energy cost from per-minute band prices plus the demand charge on
the peak concurrent load, kept as an integer numerator over a common
denominator so comparisons never float. Small instances are solved
exactly by depth-first search with capacity pruning; larger ones by
regret-ordered greedy placement plus single-job local search. Either
way the operator's baseline schedule is evaluated as a candidate, so
the returned plan is never worse than doing nothing -- the property
the seeded tests hammer.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.tariffs import get_tariff, minute_prices, tariff_bands

EXACT_LIMIT = 200_000


@dataclass(frozen=True)
class Job:
    code: str
    earliest: int
    latest_finish: int
    duration: int
    power_milli_kw: int
    baseline_start: int

    def starts(self, slot: int) -> list[int]:
        first = arithmetic.ceil_div(self.earliest, slot) * slot
        return list(range(first, self.latest_finish - self.duration + 1, slot))


def parse_jobs(spec: str) -> list[Job]:
    """``CODE=earliest,latest,duration,power_milli_kw,baseline;...`` times HH:MM."""
    jobs: list[Job] = []
    for chunk in spec.split(";"):
        code, sep, rest = chunk.partition("=")
        fields = [part.strip() for part in rest.split(",")]
        if not sep or len(fields) != 5:
            raise ValidationError(
                f"job entries look like CODE=HH:MM,HH:MM,mins,milli-kW,HH:MM: {chunk!r}"
            )
        try:
            duration, power = int(fields[2]), int(fields[3])
        except ValueError:
            raise ValidationError(f"job duration/power must be numbers: {chunk!r}") from None
        jobs.append(
            Job(
                v.require_code(code.strip(), "job code"),
                ec.minute_of_day(fields[0], "job earliest"),
                ec.minute_of_day(fields[1], "job latest finish"),
                duration,
                power,
                ec.minute_of_day(fields[4], "job baseline start"),
            )
        )
    if not jobs:
        raise ValidationError("at least one job is required")
    return jobs


def validate_jobs(jobs: list[Job], slot: int) -> None:
    v.require_int(slot, "slot minutes", 1, 240)
    if ec.MINUTES_PER_DAY % slot:
        raise ValidationError(f"slot minutes must divide a day: {slot}")
    codes = [job.code for job in jobs]
    if len(set(codes)) != len(codes):
        raise ValidationError("job codes must be unique")
    for job in jobs:
        v.require_int(job.duration, f"job {job.code} duration", 1, ec.MINUTES_PER_DAY)
        v.require_int(job.power_milli_kw, f"job {job.code} power (milli-kW)", 1, 10**9)
        if job.duration % slot or job.baseline_start % slot:
            raise ValidationError(
                f"job {job.code} duration/baseline must align to {slot}-minute slots"
            )
        if job.earliest + job.duration > job.latest_finish:
            raise ValidationError(f"job {job.code} cannot fit its window")
        if not job.earliest <= job.baseline_start <= job.latest_finish - job.duration:
            raise ValidationError(f"job {job.code} baseline start is outside its window")


def _profile(jobs: list[Job], starts: list[int]) -> list[int]:
    load = [0] * ec.MINUTES_PER_DAY
    for job, start in zip(jobs, starts, strict=True):
        for minute in range(start, start + job.duration):
            load[minute] += job.power_milli_kw
    return load


def objective(
    jobs: list[Job], starts: list[int], prices: list[int], demand_millicents_per_kw: int
) -> tuple[int, int]:
    """(cost numerator over 60e6 cents, peak milli-kW) for a schedule."""
    energy_num = sum(
        job.power_milli_kw * sum(prices[s : s + job.duration])
        for job, s in zip(jobs, starts, strict=True)
    )
    peak = max(_profile(jobs, starts), default=0)
    return energy_num + peak * demand_millicents_per_kw * 60, peak


def cost_cents(numerator: int) -> int:
    return arithmetic.round_div(numerator, 60_000_000)


def _feasible(jobs: list[Job], starts: list[int], capacity: int | None) -> bool:
    return capacity is None or max(_profile(jobs, starts), default=0) <= capacity


def _exact(
    jobs: list[Job], options: list[list[int]], prices: list[int], demand: int, capacity: int | None
) -> list[int] | None:
    best: list[int] | None = None
    best_num: int | None = None
    for starts in itertools.product(*options):
        starts_list = list(starts)
        if not _feasible(jobs, starts_list, capacity):
            continue
        num, _ = objective(jobs, starts_list, prices, demand)
        if best_num is None or num < best_num:
            best, best_num = starts_list, num
    return best


def _greedy(
    jobs: list[Job], options: list[list[int]], prices: list[int], demand: int, capacity: int | None
) -> list[int] | None:
    """Place jobs by descending regret (best vs second-best energy cost)."""
    energy = [
        [job.power_milli_kw * sum(prices[s : s + job.duration]) for s in opts]
        for job, opts in zip(jobs, options, strict=True)
    ]
    order = sorted(
        range(len(jobs)),
        key=lambda i: -(sorted(energy[i])[1] - min(energy[i]) if len(energy[i]) > 1 else 0),
    )
    starts: list[int | None] = [None] * len(jobs)
    load = [0] * ec.MINUTES_PER_DAY
    for index in order:
        job = jobs[index]
        ranked = sorted(range(len(options[index])), key=lambda k: energy[index][k])
        for rank in ranked:
            start = options[index][rank]
            if capacity is None or all(
                load[m] + job.power_milli_kw <= capacity for m in range(start, start + job.duration)
            ):
                starts[index] = start
                for minute in range(start, start + job.duration):
                    load[minute] += job.power_milli_kw
                break
        if starts[index] is None:
            return None
    return [int(s) for s in starts if s is not None]


def _local_search(
    jobs: list[Job],
    starts: list[int],
    options: list[list[int]],
    prices: list[int],
    demand: int,
    capacity: int | None,
) -> list[int]:
    """Single-job moves until no strict improvement (bounded passes)."""
    best_num, _ = objective(jobs, starts, prices, demand)
    for _ in range(50):
        improved = False
        for index in range(len(jobs)):
            for start in options[index]:
                if start == starts[index]:
                    continue
                trial = [*starts[:index], start, *starts[index + 1 :]]
                if not _feasible(jobs, trial, capacity):
                    continue
                num, _ = objective(jobs, trial, prices, demand)
                if num < best_num:
                    starts, best_num, improved = trial, num, True
        if not improved:
            break
    return starts


def optimise(
    jobs: list[Job],
    prices: list[int],
    demand_millicents_per_kw: int,
    slot: int = 15,
    capacity_milli_kw: int | None = None,
) -> dict[str, Any]:
    """Best schedule found; never worse than the baseline schedule."""
    validate_jobs(jobs, slot)
    if capacity_milli_kw is not None:
        v.require_int(capacity_milli_kw, "capacity (milli-kW)", 1, 10**9)
        if any(job.power_milli_kw > capacity_milli_kw for job in jobs):
            raise ConflictError("a job's power exceeds the capacity cap on its own")
    options = [job.starts(slot) for job in jobs]
    baseline = [job.baseline_start for job in jobs]
    if not _feasible(jobs, baseline, capacity_milli_kw):
        raise ConflictError("baseline schedule already breaches the capacity cap")
    space = 1
    for opts in options:
        space *= len(opts)
    if space <= EXACT_LIMIT:
        chosen, method = (
            _exact(jobs, options, prices, demand_millicents_per_kw, capacity_milli_kw),
            "exact",
        )
    else:
        greedy = _greedy(jobs, options, prices, demand_millicents_per_kw, capacity_milli_kw)
        chosen = (
            _local_search(
                jobs, greedy, options, prices, demand_millicents_per_kw, capacity_milli_kw
            )
            if greedy
            else None
        )
        method = "greedy+local"
    candidates = [s for s in (chosen, baseline) if s is not None]
    scored = [(objective(jobs, s, prices, demand_millicents_per_kw), s) for s in candidates]
    (best_num, best_peak), best = min(scored, key=lambda pair: pair[0][0])
    base_num, base_peak = objective(jobs, baseline, prices, demand_millicents_per_kw)
    return {
        "starts": best,
        "method": method if best is chosen else "baseline",
        "baseline_cost_cents": cost_cents(base_num),
        "optimised_cost_cents": cost_cents(best_num),
        "savings_cents": cost_cents(base_num) - cost_cents(best_num),
        "baseline_peak_milli_kw": base_peak,
        "optimised_peak_milli_kw": best_peak,
        "baseline_numerator": base_num,
        "optimised_numerator": best_num,
    }


@mutation
def plan_shift(
    db: Database,
    actor: str,
    code: str,
    tariff_code: str,
    planned_for: str,
    jobs_spec: str,
    slot_minutes: int = 15,
    capacity_milli_kw: int | None = None,
) -> Row:
    """Optimise a day's wash jobs against a tariff and persist the plan."""
    tariff = get_tariff(db, tariff_code)
    if tariff["status"] == "retired":
        raise ConflictError(f"tariff {tariff_code} is retired")
    day = v.parse_date(planned_for, "planned for")
    jobs = parse_jobs(jobs_spec)
    prices = minute_prices(tariff_bands(db, int(tariff["id"])), day.weekday())
    result = optimise(
        jobs, prices, int(tariff["demand_millicents_per_kw"]), slot_minutes, capacity_milli_kw
    )
    plan_id = ec.insert_coded(
        db,
        "shift_plans",
        "shift plan",
        {
            "code": code,
            "tariff_id": tariff["id"],
            "planned_for": day.isoformat(),
            "slot_minutes": slot_minutes,
            "capacity_milli_kw": capacity_milli_kw,
            "jobs_n": len(jobs),
            "baseline_cost_cents": result["baseline_cost_cents"],
            "optimised_cost_cents": result["optimised_cost_cents"],
            "savings_cents": result["savings_cents"],
            "baseline_peak_milli_kw": result["baseline_peak_milli_kw"],
            "optimised_peak_milli_kw": result["optimised_peak_milli_kw"],
            "method": result["method"],
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    for job, start in zip(jobs, result["starts"], strict=True):
        db.execute(
            "INSERT INTO shift_plan_jobs (plan_id, job_code, earliest_minute,"
            " latest_finish_minute, duration_minutes, power_milli_kw,"
            " baseline_start_minute, chosen_start_minute, energy_milli_kwh)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                job.code,
                job.earliest,
                job.latest_finish,
                job.duration,
                job.power_milli_kw,
                job.baseline_start,
                start,
                ec.power_energy_milli_kwh(job.power_milli_kw, job.duration),
            ),
        )
    ec.audit(
        db,
        actor,
        "energy.shift_plan",
        "shift_plan",
        plan_id,
        {"tariff": tariff_code, "savings_cents": result["savings_cents"]},
    )
    return get_shift_plan(db, code)


def get_shift_plan(db: Database, code: str) -> Row:
    plan = ec.get_coded(
        db,
        "SELECT s.*, t.code AS tariff_code FROM shift_plans s"
        " JOIN energy_tariffs t ON t.id = s.tariff_id WHERE s.code = ?",
        code,
        "shift plan",
    )
    plan["jobs"] = db.query(
        "SELECT * FROM shift_plan_jobs WHERE plan_id = ? ORDER BY job_code", (plan["id"],)
    )
    for job in plan["jobs"]:
        job["baseline_start"] = ec.clock(int(job["baseline_start_minute"]))
        job["chosen_start"] = ec.clock(int(job["chosen_start_minute"]))
    return plan


def list_shift_plans(db: Database, limit: int = 500) -> list[Row]:
    return ec.list_rows(db, "shift_plans", limit, None, ())


def shift_sensitivity(
    jobs: list[Job],
    prices: list[int],
    demand_millicents_per_kw: int,
    slots: tuple[int, ...] = (60, 30, 15),
) -> list[dict[str, Any]]:
    """Savings at several slot granularities: finer slots, more freedom.

    Jobs whose duration/baseline do not align to a slot are reported
    as infeasible for that granularity rather than silently rounded.
    """
    rows: list[dict[str, Any]] = []
    for slot in slots:
        try:
            result = optimise(jobs, prices, demand_millicents_per_kw, slot)
        except ValidationError as exc:
            rows.append({"slot_minutes": slot, "feasible": False, "reason": exc.message})
            continue
        rows.append(
            {
                "slot_minutes": slot,
                "feasible": True,
                "method": result["method"],
                "savings_cents": result["savings_cents"],
                "optimised_cost_cents": result["optimised_cost_cents"],
            }
        )
    return rows


def flexibility(jobs: list[Job]) -> dict[str, Any]:
    """How much of the load can actually move: slack per job in minutes."""
    validate_jobs(jobs, 1)
    slack = [job.latest_finish - job.duration - job.earliest for job in jobs]
    total_energy = sum(ec.power_energy_milli_kwh(j.power_milli_kw, j.duration) for j in jobs)
    movable = sum(
        ec.power_energy_milli_kwh(j.power_milli_kw, j.duration)
        for j, s in zip(jobs, slack, strict=True)
        if s > 0
    )
    return {
        "jobs": len(jobs),
        "total_slack_minutes": sum(slack),
        "min_slack_minutes": min(slack, default=0),
        "movable_energy_milli_kwh": movable,
        "total_energy_milli_kwh": total_energy,
        "movable_bps": movable * 10000 // total_energy if total_energy else 0,
    }


def carbon_adjusted_prices(
    prices: list[int], grams_per_kwh: list[int], carbon_cents_per_tonne: int
) -> list[int]:
    """Band prices plus a carbon price, for carbon-aware shifting.

    Grid carbon intensity varies by hour like price does; adding
    ``grams/kWh x cents/tonne`` (millicents = grams x price / 1000)
    lets the same optimiser trade money against emissions at a
    stated exchange rate instead of pretending they align.
    """
    if len(prices) != len(grams_per_kwh):
        raise ValidationError("prices and carbon intensities must align by minute")
    v.require_int(carbon_cents_per_tonne, "carbon price (cents/tonne)", 0, 10**9)
    return [
        price + arithmetic.round_div(grams * carbon_cents_per_tonne, 1000)
        for price, grams in zip(prices, grams_per_kwh, strict=True)
    ]


def plan_week(
    jobs: list[Job],
    prices_by_weekday: list[list[int]],
    demand_millicents_per_kw: int,
    slot: int = 15,
    capacity_milli_kw: int | None = None,
) -> dict[str, Any]:
    """Optimise the same job set across a week of weekday price shapes."""
    if len(prices_by_weekday) != 7:
        raise ValidationError("a week needs seven weekday price shapes")
    days = []
    for weekday, prices in enumerate(prices_by_weekday):
        result = optimise(jobs, prices, demand_millicents_per_kw, slot, capacity_milli_kw)
        days.append(
            {
                "weekday": ec.WEEKDAY_NAMES[weekday],
                "baseline_cost_cents": result["baseline_cost_cents"],
                "optimised_cost_cents": result["optimised_cost_cents"],
                "savings_cents": result["savings_cents"],
                "starts": result["starts"],
            }
        )
    return {
        "days": days,
        "baseline_cost_cents": sum(int(d["baseline_cost_cents"]) for d in days),
        "optimised_cost_cents": sum(int(d["optimised_cost_cents"]) for d in days),
        "savings_cents": sum(int(d["savings_cents"]) for d in days),
    }
