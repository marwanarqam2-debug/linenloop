"""Charge runs: a shared pool split exactly across owners.

Plant overhead, a delivery round or a loss pool is rarely one
venue's alone. A run names a period, a pool of cents and the
driver that apportions it -- towels issued, fixture attendance
or spa sessions in that period -- and splits the pool across
the venues and gym sites that drove it by largest remainder,
so lines sum to the pool to the cent and shares to exactly
10000 basis points. A period with no driver activity is
refused rather than split by invention. Finalising is a second
person's act; a finalised run is the record and does not move.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.leisure_common import (
    BPS_WHOLE,
    allocate_exact,
    insert_child_row,
    require_cents,
    require_second_person,
    stamp,
)
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

DRIVER_KINDS = ("towel_issued", "attendance", "spa_sessions")
RUN_STATUSES = ("draft", "finalised", "void")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("finalised", "void"),
    "finalised": (),
    "void": (),
}

_SELECT = "SELECT x.* FROM leisure_charge_runs x"

# Driver activity per subject in a period. Subject keys are
# "venue:CODE" / "gym_site:CODE" so one run can mix owners.
_DRIVER_SQL = {
    "towel_issued": (
        "SELECT CASE WHEN p.venue_id IS NOT NULL THEN 'venue' ELSE 'gym_site' END"
        "   AS subject_kind,"
        " COALESCE(vn.code, gs.code) AS subject_code,"
        " COALESCE(SUM(x.issued_count), 0) AS qty"
        " FROM leisure_towel_counts x"
        " JOIN leisure_towel_programmes p ON p.id = x.programme_id"
        " LEFT JOIN leisure_venues vn ON vn.id = p.venue_id"
        " LEFT JOIN leisure_gym_sites gs ON gs.id = p.gym_site_id"
        " WHERE x.status = 'recorded' AND x.counted_on BETWEEN ? AND ?"
        " GROUP BY subject_kind, subject_code"
    ),
    "attendance": (
        "SELECT 'venue' AS subject_kind, vn.code AS subject_code,"
        " COALESCE(SUM(CASE WHEN x.actual_attendance > 0"
        "   THEN x.actual_attendance ELSE x.expected_attendance END), 0) AS qty"
        " FROM leisure_fixtures x JOIN leisure_venues vn ON vn.id = x.venue_id"
        " WHERE x.status <> 'cancelled'"
        " AND substr(x.starts_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY vn.code"
    ),
    "spa_sessions": (
        "SELECT 'venue' AS subject_kind, vn.code AS subject_code,"
        " COALESCE(SUM(x.session_count), 0) AS qty"
        " FROM leisure_spa_sessions x"
        " JOIN leisure_spa_treatments t ON t.id = x.treatment_id"
        " JOIN leisure_venues vn ON vn.id = t.venue_id"
        " WHERE x.status = 'recorded' AND x.session_on BETWEEN ? AND ?"
        " GROUP BY vn.code"
    ),
}


@mutation
def add_charge_run(
    db: Database,
    actor: str,
    code: str,
    period_start: str,
    period_end: str,
    driver_kind: str,
    pool_cents: int,
) -> Row:
    code = v.require_code(code, "charge run code")
    start, end = v.parse_period(period_start, period_end)
    driver = v.require_choice(driver_kind, DRIVER_KINDS, "driver kind")
    pool = require_cents(pool_cents, "pool cents", 1)
    activity = [
        row
        for row in db.query(_DRIVER_SQL[driver], (start.isoformat(), end.isoformat()))
        if int(row["qty"]) > 0
    ]
    if not activity:
        raise ConflictError(
            f"no {driver} activity between {start} and {end};"
            " a charge pool needs something to apportion against"
        )
    quantities = [
        (f"{row['subject_kind']}:{row['subject_code']}", int(row["qty"])) for row in activity
    ]
    cents = allocate_exact(pool, quantities)
    shares = allocate_exact(BPS_WHOLE, quantities)
    run_id = create_coded(
        db,
        actor,
        "leisure_charge_runs",
        "leisure_charge_run",
        "charge run",
        {
            "code": code,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "driver_kind": driver,
            "pool_cents": pool,
            "driver_total": sum(qty for _, qty in quantities),
            "allocated_cents": sum(cents.values()),
            "created_by": actor,
            "created_at": stamp(),
        },
        detail={"code": code, "driver_kind": driver, "pool_cents": pool},
    )
    for row in activity:
        key = f"{row['subject_kind']}:{row['subject_code']}"
        insert_child_row(
            db,
            "leisure_charge_lines",
            {
                "run_id": run_id,
                "subject_kind": str(row["subject_kind"]),
                "subject_code": str(row["subject_code"]),
                "driver_qty": int(row["qty"]),
                "share_bps": shares[key],
                "allocated_cents": cents[key],
            },
        )
    return get_charge_run(db, code)


def get_charge_run(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _SELECT, code, "charge run")
    row["lines"] = list_child_rows(db, "leisure_charge_lines", "run_id", int(row["id"]), 10000)
    row["lines"].sort(key=lambda line: (-int(line["allocated_cents"]), str(line["subject_code"])))
    return row


def list_charge_runs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, RUN_STATUSES)
    return list_select(db, _SELECT, "x.period_end, x.code", limit, ("x.status", cleaned))


@mutation
def finalise_charge_run(db: Database, actor: str, code: str, on: str) -> Row:
    """Finalise a draft run; the drafter never finalises their own."""
    run = get_charge_run(db, code)
    if run["status"] != "draft":
        raise StateError(f"charge run {code} is {run['status']}; only a draft finalises")
    require_second_person(actor, str(run["created_by"]), f"charge run {code} finalisation")
    day = v.parse_date(on, "finalisation date")
    move_status(
        db,
        actor,
        "leisure_charge_runs",
        "leisure_charge_run",
        "charge run",
        run,
        "finalised",
        _TRANSITIONS,
        extra={"finalised_by": actor, "finalised_on": day.isoformat()},
    )
    return get_charge_run(db, code)


@mutation
def void_charge_run(db: Database, actor: str, code: str) -> Row:
    run = get_charge_run(db, code)
    move_status(
        db,
        actor,
        "leisure_charge_runs",
        "leisure_charge_run",
        "charge run",
        run,
        "void",
        _TRANSITIONS,
    )
    return get_charge_run(db, code)
