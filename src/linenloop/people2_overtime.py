"""Overtime allocation for fairness, not cheapness.

Overtime optimisation already finds the cheapest compliant cover.
This module allocates a fixed pool of overtime minutes the other
way: each worker carries a rolling prior total and a cap, and the
pool is water-filled minute by minute to whoever's resulting
total is currently lowest (ties by worker code), so the final
totals are as equal as caps allow -- the lexicographically
fairest distribution, computed exactly. Ineligible workers and
workers at cap receive nothing. The round then reports the
fairness it achieved: spread, population variance in milli-units
and the Gini coefficient in basis points over resulting totals,
beside the exact cost at each worker's hourly rate. A pool that
cannot fit under the caps is refused, not silently shrunk.
"""

from __future__ import annotations

import heapq
from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.people2_common import (
    insert_child_row,
    require_cents,
    require_count,
    round_div,
    round_fraction,
    stamp,
    variance_milli,
    worker_code,
)
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

ROUND_STATUSES = ("draft", "allocated", "closed")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("allocated", "closed"),
    "allocated": ("closed",),
    "closed": (),
}
_SELECT = "SELECT x.* FROM people2_overtime_rounds x"

# (worker, eligible, cap_minutes, prior_minutes, rate_cents_per_hour)
Entry = tuple[str, bool, int, int, int]


def parse_entries(text: str) -> list[Entry]:
    """``WORKER:cap:prior:rate`` entries, ``!`` prefix = ineligible."""
    entries: list[Entry] = []
    for part in text.split(";"):
        token = part.strip()
        if not token:
            raise ValidationError("entries must be WORKER:cap:prior:rate separated by ';'")
        eligible = not token.startswith("!")
        pieces = token.lstrip("!").split(":")
        if len(pieces) != 4:
            raise ValidationError(f"entry must be WORKER:cap:prior:rate: {token!r}")
        try:
            cap, prior, rate = (int(pieces[1]), int(pieces[2]), int(pieces[3]))
        except ValueError:
            raise ValidationError(f"entry numbers must be integers: {token!r}") from None
        entries.append((pieces[0], eligible, cap, prior, rate))
    if not entries:
        raise ValidationError("an overtime round needs at least one entry")
    return entries


@mutation
def add_overtime_round(
    db: Database,
    actor: str,
    code: str,
    name: str,
    period_start: str,
    period_end: str,
    total_minutes: int,
    entries: list[Entry],
) -> Row:
    start, end = v.parse_period(period_start, period_end)
    total = require_count(total_minutes, "total minutes", 1, 1000000)
    if not entries:
        raise ValidationError("an overtime round needs at least one entry")
    seen: set[str] = set()
    cleaned: list[Entry] = []
    capacity = 0
    for worker, eligible, cap, prior, rate in entries:
        worker = worker_code(worker)
        if worker in seen:
            raise ConflictError(f"worker {worker} appears twice in the round")
        seen.add(worker)
        if type(eligible) is not bool:
            raise ValidationError("eligible must be true or false")
        cap = require_count(cap, "cap minutes", 0, 100000)
        prior = require_count(prior, "prior minutes", 0, 1000000)
        rate = require_cents(rate, "rate cents per hour")
        if eligible:
            capacity += cap
        cleaned.append((worker, eligible, cap, prior, rate))
    if capacity < total:
        raise ConflictError(f"eligible caps total {capacity} minutes; the pool is {total}")
    round_id = create_coded(
        db,
        actor,
        "people2_overtime_rounds",
        "people2_overtime_round",
        "overtime round",
        {
            "code": v.require_code(code, "overtime round code"),
            "name": v.require_text(name, "round name"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "total_minutes": total,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    for worker, eligible, cap, prior, rate in cleaned:
        insert_child_row(
            db,
            "people2_overtime_entries",
            {
                "round_id": round_id,
                "worker_code": worker,
                "eligible": 1 if eligible else 0,
                "cap_minutes": cap,
                "prior_minutes": prior,
                "rate_cents_per_hour": rate,
            },
        )
    return get_overtime_round(db, code)


def get_overtime_round(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "overtime round")


def list_overtime_rounds(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, ROUND_STATUSES)
    return list_select(db, _SELECT, "x.period_start, x.code", limit, ("x.status", cleaned))


def round_entries(db: Database, round_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM people2_overtime_entries WHERE round_id = ? ORDER BY worker_code",
        (round_id,),
    )


def _gini_bps(values: list[int]) -> int:
    if not values or sum(values) == 0:
        return 0
    ordered = sorted(values)
    n = len(ordered)
    weighted = sum((i + 1) * value for i, value in enumerate(ordered))
    gini = Fraction(2 * weighted, n * sum(ordered)) - Fraction(n + 1, n)
    return round_fraction(gini * 10000)


@mutation
def allocate_overtime(db: Database, actor: str, code: str) -> Row:
    round_row = get_overtime_round(db, code)
    if round_row["status"] != "draft":
        raise ConflictError(f"overtime round {code} is {round_row['status']}, not draft")
    entries = round_entries(db, int(round_row["id"]))
    pool = int(round_row["total_minutes"])
    # Water-filling: always give the next minute to the eligible
    # worker whose resulting total is lowest (worker code breaks
    # ties), which equalises totals as far as caps allow.
    heap: list[tuple[int, str, int]] = []
    allocated: dict[int, int] = {}
    for entry in entries:
        allocated[int(entry["id"])] = 0
        if entry["eligible"] and int(entry["cap_minutes"]) > 0:
            heapq.heappush(
                heap, (int(entry["prior_minutes"]), str(entry["worker_code"]), int(entry["id"]))
            )
    caps = {int(e["id"]): int(e["cap_minutes"]) for e in entries}
    while pool > 0:
        if not heap:
            raise ConflictError("eligible caps exhausted before the pool was allocated")
        total, worker, entry_id = heapq.heappop(heap)
        allocated[entry_id] += 1
        pool -= 1
        if allocated[entry_id] < caps[entry_id]:
            heapq.heappush(heap, (total + 1, worker, entry_id))
    total_cost = 0
    totals: list[int] = []
    for entry in entries:
        minutes = allocated[int(entry["id"])]
        cost = round_div(minutes * int(entry["rate_cents_per_hour"]), 60)
        total_cost += cost
        if entry["eligible"]:
            totals.append(int(entry["prior_minutes"]) + minutes)
        db.execute(
            "UPDATE people2_overtime_entries SET allocated_minutes = ?,"
            " cost_cents = ? WHERE id = ?",
            (minutes, cost, entry["id"]),
        )
    move_status(
        db,
        actor,
        "people2_overtime_rounds",
        "people2_overtime_round",
        "overtime round",
        round_row,
        "allocated",
        TRANSITIONS,
        extra={
            "allocated_minutes": int(round_row["total_minutes"]),
            "total_cost_cents": total_cost,
            "max_total_minutes": max(totals) if totals else 0,
            "min_total_minutes": min(totals) if totals else 0,
            "variance_milli": variance_milli(totals),
            "gini_bps": _gini_bps(totals),
        },
    )
    return overtime_detail(db, code)


def overtime_detail(db: Database, code: str) -> Row:
    round_row = get_overtime_round(db, code)
    return {**round_row, "entries": round_entries(db, int(round_row["id"]))}


@mutation
def close_overtime_round(db: Database, actor: str, code: str) -> Row:
    round_row = get_overtime_round(db, code)
    move_status(
        db,
        actor,
        "people2_overtime_rounds",
        "people2_overtime_round",
        "overtime round",
        round_row,
        "closed",
        TRANSITIONS,
    )
    audit_row(
        db,
        actor,
        "people2_overtime_round.close",
        "people2_overtime_round",
        int(round_row["id"]),
        {"code": code},
    )
    return get_overtime_round(db, code)


def overtime_fairness(db: Database, period_start: str, period_end: str) -> Row:
    """Per-worker overtime totals over allocated rounds in a period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT e.worker_code, SUM(e.allocated_minutes) AS minutes,"
        " SUM(e.cost_cents) AS cost_cents, COUNT(*) AS rounds"
        " FROM people2_overtime_entries e"
        " JOIN people2_overtime_rounds r ON r.id = e.round_id"
        " WHERE r.status IN ('allocated', 'closed')"
        " AND r.period_start >= ? AND r.period_end <= ?"
        " GROUP BY e.worker_code ORDER BY minutes DESC, e.worker_code",
        (start.isoformat(), end.isoformat()),
    )
    minutes = [int(r["minutes"]) for r in rows]
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "workers": rows,
        "total_minutes": sum(minutes),
        "max_minutes": max(minutes) if minutes else 0,
        "min_minutes": min(minutes) if minutes else 0,
        "variance_milli": variance_milli(minutes),
        "gini_bps": _gini_bps(minutes),
    }
