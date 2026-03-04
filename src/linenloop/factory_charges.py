"""Charge runs apportioned by line and shift, to the cent.

A run covers whole weeks at one plant. Direct cost is exact:
every active worker is charged their role programme's weekly
rate for each week of the period. The shared service pool --
locker-room, transport, administration -- is apportioned across
(line, shift) groups by headcount with largest-remainder
apportionment, so the lines sum to the pool exactly and the run
total is direct plus pool with no cent created or lost. Workers
with no line or shift form their own group rather than vanishing
from the charge. One run per plant per period; finalising is
second-person, and a finalised run is the invoice record.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.factory_common import (
    allocate_exact,
    insert_child_row,
    require_cents,
    require_second_person,
    stamp,
)
from linenloop.factory_plants import require_active_plant
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select

CHARGE_STATUSES = ("draft", "finalised")

_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM factory_charge_runs x"
    " JOIN factory_plants p ON p.id = x.plant_id"
)


@mutation
def add_charge_run(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    period_start: str,
    period_end: str,
    pool_cents: int = 0,
) -> Row:
    code = v.require_code(code, "charge run code")
    start, end = v.parse_period(period_start, period_end)
    days = (end - start).days + 1
    if days % 7:
        raise ValidationError(f"a charge period must cover whole weeks; {days} day(s) does not")
    weeks = days // 7
    pool = require_cents(pool_cents, "shared pool cents")
    plant = require_active_plant(db, plant_code)
    existing = db.query_one(
        "SELECT code FROM factory_charge_runs WHERE plant_id = ?"
        " AND period_start = ? AND period_end = ?",
        (plant["id"], start.isoformat(), end.isoformat()),
    )
    if existing is not None:
        raise ConflictError(
            f"plant {plant_code} already has charge run {existing['code']} for this period"
        )
    # One grouped query: headcount and direct weekly cost per
    # (line, shift), priced through each worker's role programme.
    groups = db.query(
        "SELECT w.line_id, w.shift_id, COUNT(*) AS workers,"
        " SUM(pr.weekly_rate_cents) AS weekly_cents FROM factory_workers w"
        " JOIN factory_programmes pr ON pr.plant_id = w.plant_id"
        "  AND pr.role_code = w.role_code AND pr.status = 'active'"
        " WHERE w.plant_id = ? AND w.status = 'active'"
        " GROUP BY w.line_id, w.shift_id ORDER BY w.line_id, w.shift_id",
        (plant["id"],),
    )
    if not groups:
        raise ValidationError(f"plant {plant_code} has no active workers to charge")
    worker_count = sum(int(group["workers"]) for group in groups)
    direct = sum(int(group["weekly_cents"]) for group in groups) * weeks
    keys = [f"{group['line_id'] or 0}:{group['shift_id'] or 0}" for group in groups]
    shared = (
        allocate_exact(
            pool, [(key, int(group["workers"])) for key, group in zip(keys, groups, strict=True)]
        )
        if pool
        else dict.fromkeys(keys, 0)
    )
    run_id = create_coded(
        db,
        actor,
        "factory_charge_runs",
        "factory_charge_run",
        "charge run",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "weeks": weeks,
            "worker_count": worker_count,
            "direct_cents": direct,
            "pool_cents": pool,
            "total_cents": direct + pool,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    for key, group in zip(keys, groups, strict=True):
        group_direct = int(group["weekly_cents"]) * weeks
        insert_child_row(
            db,
            "factory_charge_lines",
            {
                "run_id": run_id,
                "line_id": group["line_id"],
                "shift_id": group["shift_id"],
                "worker_count": int(group["workers"]),
                "direct_cents": group_direct,
                "shared_cents": shared[key],
                "amount_cents": group_direct + shared[key],
            },
        )
    return charge_detail(db, code)


def get_charge_run(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "charge run")


def charge_detail(db: Database, code: str) -> Row:
    """One run with its apportioned lines, line and shift named."""
    run = get_charge_run(db, code)
    run["lines"] = db.query(
        "SELECT cl.*, l.code AS line_code, s.code AS shift_code"
        " FROM factory_charge_lines cl"
        " LEFT JOIN factory_lines l ON l.id = cl.line_id"
        " LEFT JOIN factory_shifts s ON s.id = cl.shift_id"
        " WHERE cl.run_id = ? ORDER BY cl.id",
        (run["id"],),
    )
    return run


def list_charge_runs(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHARGE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.period_end, x.code",
        limit,
        ("p.code", plant_code or None),
        ("x.status", cleaned),
    )


@mutation
def finalise_charge_run(db: Database, actor: str, code: str, on: str) -> Row:
    run = get_charge_run(db, code)
    if run["status"] != "draft":
        raise StateError(f"charge run {code} is {run['status']}; it cannot be finalised")
    require_second_person(actor, str(run["created_by"]), f"charge run {code} finalising")
    day = v.parse_date(on, "finalised on")
    if day < v.parse_date(str(run["period_end"]), "period end"):
        raise ValidationError("a charge run cannot be finalised before its period ends")
    db.execute(
        "UPDATE factory_charge_runs SET status = 'finalised', finalised_by = ?,"
        " finalised_on = ? WHERE id = ?",
        (actor, day.isoformat(), run["id"]),
    )
    audit_row(
        db,
        actor,
        "factory_charge_run.finalise",
        "factory_charge_run",
        int(run["id"]),
        {"code": code, "total_cents": int(run["total_cents"])},
    )
    return charge_detail(db, code)
