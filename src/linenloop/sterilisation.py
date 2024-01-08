"""Sterilisation cycles: the event that makes assembled packs sterile.

A cycle binds one method, one steriliser and assembled packs whose
types declare that method. A pass outside the method temperature/
duration window is refused; failures quarantine packs. Cost splits
exactly across packs; expiry is finish date plus shelf life."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.healthcare_common import (
    STERILISATION_METHODS,
    checked_moment,
    expiry_date,
    insert_row,
    parse_moment_text,
    require_cents,
    require_count,
    set_pack_status,
    update_row,
)
from linenloop.money import split_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.sterile_packs import get_pack

CYCLE_STATUSES = ("running", "passed", "failed", "aborted")
INDICATOR_RESULTS = ("pass", "fail")
_SELECT = (
    "SELECT c.*, (SELECT COUNT(*) FROM cycle_packs cp WHERE cp.cycle_id = c.id)"
    "   AS pack_count,"
    " (SELECT COUNT(*) FROM cycle_packs cp WHERE cp.cycle_id = c.id"
    "   AND cp.result = 'passed') AS passed_packs"
    " FROM sterilisation_cycles c"
)


@mutation
def create_cycle(
    db: Database,
    actor: str,
    code: str,
    method: str,
    steriliser_label: str,
    started_at: str,
    pack_codes: list[str],
    capacity_packs: int,
) -> Row:
    """Start a cycle over assembled packs of one declared method."""
    code = v.require_code(code, "cycle code")
    method = v.require_choice(method, tuple(STERILISATION_METHODS), "sterilisation method")
    capacity = require_count(capacity_packs, "capacity packs", 1, 10000)
    if not pack_codes:
        raise ValidationError("a sterilisation cycle needs at least one pack")
    if len(set(pack_codes)) != len(pack_codes):
        raise ValidationError("pack codes must not repeat within a cycle")
    if len(pack_codes) > capacity:
        raise ConflictError(f"cycle {code} holds {capacity} pack(s), {len(pack_codes)} named")
    packs = [get_pack(db, pack_code) for pack_code in pack_codes]
    for pack in packs:
        if pack["status"] != "assembled":
            raise StateError(
                f"pack {pack['code']} is {pack['status']}; cycles take assembled packs"
            )
        if pack["method"] != method:
            raise ConflictError(
                f"pack {pack['code']} declares {pack['method']}, cycle runs {method}"
            )
    ensure_new_code(db, "sterilisation_cycles", code, "sterilisation cycle")
    cycle_id = insert_row(
        db,
        "sterilisation_cycles",
        {
            "code": code,
            "method": method,
            "steriliser_label": v.require_text(steriliser_label, "steriliser", 100),
            "capacity_packs": capacity,
            "started_at": checked_moment(started_at, "started at"),
            "operator": actor,
            "created_at": utc_now(),
        },
    )
    for pack in packs:
        insert_row(db, "cycle_packs", {"cycle_id": cycle_id, "pack_id": int(pack["id"])})
        set_pack_status(
            db, actor, pack, "sterilisation_start", "sterilising", started_at, reference=code
        )
    db.audit(
        actor, "cycle.create", "sterilisation_cycle", cycle_id, {"code": code, "packs": len(packs)}
    )
    return get_cycle(db, code)


def get_cycle(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE c.code = ?", code, "sterilisation cycle", "cycle code"
    )


def list_cycles(
    db: Database,
    status: str | None = None,
    method: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CYCLE_STATUSES)
    method = (
        v.require_choice(method, tuple(STERILISATION_METHODS), "sterilisation method")
        if method
        else None
    )
    return list_select(
        db, _SELECT, "c.started_at DESC, c.code", limit, ("c.status", status), ("c.method", method)
    )


def list_cycle_packs(db: Database, cycle_code: str) -> list[Row]:
    cycle = get_cycle(db, cycle_code)
    return db.query(
        "SELECT p.code AS pack_code, p.status AS pack_status,"
        " t.code AS pack_type_code, cp.result, cp.allocated_cents,"
        " p.expires_on"
        " FROM cycle_packs cp JOIN sterile_packs p ON p.id = cp.pack_id"
        " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
        " WHERE cp.cycle_id = ? ORDER BY p.code",
        (cycle["id"],),
    )


def _cycle_packs(db: Database, cycle: Row) -> list[Row]:
    return db.query(
        "SELECT p.*, t.code AS pack_type_code, t.shelf_life_days"
        " FROM cycle_packs cp JOIN sterile_packs p ON p.id = cp.pack_id"
        " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
        " WHERE cp.cycle_id = ? ORDER BY p.code",
        (cycle["id"],),
    )


@mutation
def complete_cycle(
    db: Database,
    actor: str,
    code: str,
    finished_at: str,
    temperature_c_x10: int,
    pressure_kpa: int,
    duration_minutes: int,
    indicator_result: str,
    cost_cents: int = 0,
    failure_reason: str = "",
) -> Row:
    """Complete a running cycle; pass physics must fit the method window."""
    cycle = get_cycle(db, code)
    if cycle["status"] != "running":
        raise StateError(f"cycle {code} is {cycle['status']}, not running")
    indicator = v.require_choice(indicator_result, INDICATOR_RESULTS, "indicator result")
    temperature = require_count(temperature_c_x10, "temperature", -500, 3000)
    pressure = require_count(pressure_kpa, "pressure kpa", 0, 1000)
    duration = require_count(duration_minutes, "duration minutes", 1, 10080)
    cost = require_cents(cost_cents, "cycle cost")
    started = parse_moment_text(str(cycle["started_at"]), "started at")
    finished = parse_moment_text(finished_at, "finished at")
    if finished <= started:
        raise ValidationError("finished at must be after started at")
    elapsed = int((finished - started).total_seconds() // 60)
    if duration > elapsed:
        raise ValidationError(
            f"duration {duration} minutes exceeds the {elapsed} minutes between start and finish"
        )
    (temp_low, temp_high), (min_minutes, max_minutes) = STERILISATION_METHODS[str(cycle["method"])]
    in_window = temp_low <= temperature <= temp_high and min_minutes <= duration <= max_minutes
    if indicator == "pass" and not in_window:
        raise ValidationError(
            f"a passed {cycle['method']} cycle needs {temp_low}-{temp_high}"
            f" tenths of a degree for {min_minutes}-{max_minutes} minutes;"
            f" recorded {temperature} for {duration} -- record a failure instead"
        )
    if indicator == "fail" and not failure_reason.strip():
        raise ValidationError("a failed cycle needs a failure reason")
    packs = _cycle_packs(db, cycle)
    shares = split_cents(cost, len(packs))
    passed = indicator == "pass"
    for pack, share in zip(packs, shares, strict=True):
        db.execute(
            "UPDATE cycle_packs SET result = ?, allocated_cents = ?"
            " WHERE cycle_id = ? AND pack_id = ?",
            ("passed" if passed else "failed", share, cycle["id"], pack["id"]),
        )
        if passed:
            set_pack_status(
                db,
                actor,
                pack,
                "sterilised",
                "sterile",
                finished_at,
                extra={
                    "sterilised_at": checked_moment(finished_at, "finished at"),
                    "expires_on": expiry_date(finished_at, int(pack["shelf_life_days"])),
                    "last_cycle_id": int(cycle["id"]),
                    "cycle_count": int(pack["cycle_count"]) + 1,
                    "last_cycle_cost_cents": share,
                },
                reference=code,
            )
        else:
            set_pack_status(
                db,
                actor,
                pack,
                "sterilisation_failed",
                "quarantined",
                finished_at,
                extra={"quarantine_reason": failure_reason.strip()},
                detail=failure_reason,
                reference=code,
            )
    update_row(
        db,
        "sterilisation_cycles",
        int(cycle["id"]),
        {
            "status": "passed" if passed else "failed",
            "finished_at": checked_moment(finished_at, "finished at"),
            "temperature_c_x10": temperature,
            "pressure_kpa": pressure,
            "duration_minutes": duration,
            "indicator_result": indicator,
            "cost_cents": cost,
            "failure_reason": v.optional_text(failure_reason, "failure reason", 500),
        },
    )
    db.audit(
        actor,
        "cycle.complete",
        "sterilisation_cycle",
        int(cycle["id"]),
        {"code": code, "result": indicator, "packs": len(packs), "cost_cents": cost},
    )
    return get_cycle(db, code)


@mutation
def abort_cycle(db: Database, actor: str, code: str, finished_at: str, reason: str) -> Row:
    """Abort a running cycle; packs return to assembled, unsterilised."""
    cycle = get_cycle(db, code)
    if cycle["status"] != "running":
        raise StateError(f"cycle {code} is {cycle['status']}, not running")
    if parse_moment_text(finished_at, "finished at") <= parse_moment_text(
        str(cycle["started_at"]), "started at"
    ):
        raise ValidationError("finished at must be after started at")
    for pack in _cycle_packs(db, cycle):
        db.execute(
            "UPDATE cycle_packs SET result = 'aborted' WHERE cycle_id = ? AND pack_id = ?",
            (cycle["id"], pack["id"]),
        )
        set_pack_status(
            db,
            actor,
            pack,
            "sterilisation_aborted",
            "assembled",
            finished_at,
            detail=reason,
            reference=code,
        )
    update_row(
        db,
        "sterilisation_cycles",
        int(cycle["id"]),
        {
            "status": "aborted",
            "finished_at": checked_moment(finished_at, "finished at"),
            "failure_reason": v.require_text(reason, "reason", 500),
        },
    )
    db.audit(actor, "cycle.abort", "sterilisation_cycle", int(cycle["id"]), {"code": code})
    return get_cycle(db, code)


def overdue_cycles(db: Database, as_of: str) -> list[Row]:
    """Running cycles older than their method's maximum exposure."""
    moment = parse_moment_text(as_of, "as of")
    rows = list_cycles(db, status="running", limit=10000)
    overdue: list[Row] = []
    for row in rows:
        started = parse_moment_text(str(row["started_at"]), "started at")
        elapsed = int((moment - started).total_seconds() // 60)
        _, (_, max_minutes) = STERILISATION_METHODS[str(row["method"])]
        if elapsed > max_minutes:
            overdue.append({**row, "elapsed_minutes": elapsed, "max_minutes": max_minutes})
    return overdue
