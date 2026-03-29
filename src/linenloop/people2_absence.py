"""Absence snapshots and their linkage to wellbeing participation.

Absence analytics already reports Bradford factors and cover
success from the operational record. This module answers the
evaluation question that record cannot: did the workers who
actually participated in a wellbeing programme absence less than
those who did not, over the same period? The input is a period
snapshot per worker (scheduled days, absence days, spells) --
deliberately a snapshot, so the comparison cohort is frozen and
reproducible -- and the report splits it by attended
participation in the named programme, giving each group's
absence rate and spell rate in basis points and the exact
difference. It reports association, not causation, and says so
in its shape: both group sizes travel with every rate.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.people2_common import (
    ratio_bps,
    require_count,
    round_div,
    stamp,
    worker_code,
)
from linenloop.people2_wellbeing import get_wellbeing_programme
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
)

_SELECT = "SELECT x.* FROM people2_absence_snapshots x"


@mutation
def add_absence_snapshot(
    db: Database,
    actor: str,
    code: str,
    worker: str,
    period_start: str,
    period_end: str,
    scheduled_days: int,
    absence_days: int = 0,
    absence_spells: int = 0,
) -> Row:
    start, end = v.parse_period(period_start, period_end)
    scheduled = require_count(scheduled_days, "scheduled days", 1, 366)
    absent = require_count(absence_days, "absence days", 0, scheduled)
    spells = require_count(absence_spells, "absence spells", 0, 366)
    if absent == 0 and spells:
        raise ConflictError("absence spells with no absence days is impossible")
    if spells > absent and absent:
        raise ConflictError("each absence spell lasts at least one day")
    worker = worker_code(worker)
    existing = db.query_one(
        "SELECT code FROM people2_absence_snapshots WHERE worker_code = ?"
        " AND period_start = ? AND period_end = ?",
        (worker, start.isoformat(), end.isoformat()),
    )
    if existing:
        raise ConflictError(
            f"worker {worker} already has snapshot {existing['code']} for this period"
        )
    create_coded(
        db,
        actor,
        "people2_absence_snapshots",
        "people2_absence_snapshot",
        "absence snapshot",
        {
            "code": v.require_code(code, "absence snapshot code"),
            "worker_code": worker,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "scheduled_days": scheduled,
            "absence_days": absent,
            "absence_spells": spells,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_absence_snapshot(db, code)


def get_absence_snapshot(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "absence snapshot")


def list_absence_snapshots(
    db: Database, period_start: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(
        db,
        _SELECT,
        "x.period_start, x.worker_code",
        limit,
        ("x.period_start", period_start or None),
    )


def _group(rows: list[Row]) -> Row:
    scheduled = sum(int(r["scheduled_days"]) for r in rows)
    absent = sum(int(r["absence_days"]) for r in rows)
    spells = sum(int(r["absence_spells"]) for r in rows)
    return {
        "workers": len(rows),
        "scheduled_days": scheduled,
        "absence_days": absent,
        "absence_spells": spells,
        "absence_rate_bps": ratio_bps(absent, scheduled),
        "spells_per_worker_milli": round_div(spells * 1000, len(rows)) if rows else 0,
    }


def absence_linkage(db: Database, programme_code: str, period_start: str, period_end: str) -> Row:
    programme = get_wellbeing_programme(db, programme_code)
    start, end = v.parse_period(period_start, period_end)
    snapshots = db.query(
        "SELECT * FROM people2_absence_snapshots"
        " WHERE period_start = ? AND period_end = ? ORDER BY worker_code",
        (start.isoformat(), end.isoformat()),
    )
    participant_rows = db.query(
        "SELECT DISTINCT pa.worker_code FROM people2_participation pa"
        " JOIN people2_initiatives i ON i.id = pa.initiative_id"
        " WHERE i.programme_id = ? AND pa.attended = 1",
        (programme["id"],),
    )
    participants = {str(r["worker_code"]) for r in participant_rows}
    joined = [r for r in snapshots if str(r["worker_code"]) in participants]
    others = [r for r in snapshots if str(r["worker_code"]) not in participants]
    joined_group = _group(joined)
    other_group = _group(others)
    difference = int(other_group["absence_rate_bps"]) - int(joined_group["absence_rate_bps"])
    return {
        "programme_code": programme_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "participants": joined_group,
        "non_participants": other_group,
        # Positive means participants absented less, in bps of
        # scheduled days; relative share of the non-participant rate.
        "absence_rate_difference_bps": difference,
        "relative_reduction_bps": ratio_bps(difference, int(other_group["absence_rate_bps"])),
        "sufficient": bool(joined) and bool(others),
    }
