"""Cold-chain rotations and inspections: the rated ensemble in use.

A rotation records one wearer's shift in the zone: how many
exposure cycles they worked, how long they were actually in the
cold and how long they rested between cycles. The programme's
rotation and rest minutes derive the allowance -- cycles times the
rotation for exposure, one rest fewer than cycles for recovery --
and any excess exposure or rest shortfall is a breach, recorded as
such rather than refused, because the shift already happened. One
rotation per wearer, programme and day may stand.

An inspection samples the ensemble in service and counts failures;
the failure share in basis points is compared with the programme's
ceiling, and the next due date is the inspection date plus the
programme's interval, stated explicitly so overdue is a query, not
a memory. Sign-off is second-person against whoever created the
programme: the rater does not pass their own ensemble.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_coldchain import programme_row
from linenloop.depot_common import (
    ratio_bps,
    require_count,
    require_second_person,
    stamp,
    worker_code,
)
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, require_active_row

_ROTATION_SELECT = (
    "SELECT x.*, p.code AS programme_code, p.zone_kind AS zone_kind"
    " FROM depot_cold_rotations x"
    " JOIN depot_cold_programmes p ON p.id = x.programme_id"
)
_INSPECTION_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM depot_cold_inspections x"
    " JOIN depot_cold_programmes p ON p.id = x.programme_id"
)


@mutation
def record_rotation(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    worker: str,
    shift_on: str,
    cycles: int,
    exposure_minutes: int,
    rest_minutes: int = 0,
) -> Row:
    worker = worker_code(worker)
    day = v.parse_date(shift_on, "shift on").isoformat()
    cycle_count = require_count(cycles, "exposure cycles", 1, 24)
    exposure = require_count(exposure_minutes, "exposure minutes", 1, 1440)
    rest = require_count(rest_minutes, "rest minutes", 0, 1440)
    programme = programme_row(db, programme_code)
    require_active_row(programme, "cold-chain programme", programme_code)
    if db.query_one(
        "SELECT id FROM depot_cold_rotations"
        " WHERE programme_id = ? AND worker_code = ? AND shift_on = ?",
        (programme["id"], worker, day),
    ):
        raise ConflictError(
            f"worker {worker} already has a rotation on programme {programme_code} for {day}"
        )
    allowed = cycle_count * int(programme["rotation_minutes"])
    required_rest = (cycle_count - 1) * int(programme["rest_minutes"])
    excess = max(0, exposure - allowed)
    shortfall = max(0, required_rest - rest)
    create_coded(
        db,
        actor,
        "depot_cold_rotations",
        "depot_cold_rotation",
        "cold rotation",
        {
            "code": v.require_code(code, "cold rotation code"),
            "programme_id": int(programme["id"]),
            "worker_code": worker,
            "shift_on": day,
            "cycles": cycle_count,
            "exposure_minutes": exposure,
            "rest_minutes": rest,
            "allowed_exposure_minutes": allowed,
            "required_rest_minutes": required_rest,
            "excess_minutes": excess,
            "rest_shortfall_minutes": shortfall,
            "result": "breach" if excess or shortfall else "compliant",
            "recorded_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_rotation(db, code)


def get_rotation(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _ROTATION_SELECT, code, "cold rotation")


def list_rotations(
    db: Database,
    programme_code: str | None = None,
    result: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, result, ("compliant", "breach"))
    return list_select(
        db,
        _ROTATION_SELECT,
        "x.shift_on, x.code",
        limit,
        ("p.code", programme_code or None),
        ("x.result", cleaned),
    )


@mutation
def record_inspection(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    inspected_on: str,
    sample_count: int,
    failed_count: int = 0,
) -> Row:
    day = v.parse_date(inspected_on, "inspected on")
    sample = require_count(sample_count, "sample count", 1)
    failed = require_count(failed_count, "failed count")
    if failed > sample:
        raise ValidationError(
            f"inspection failed {failed} of a {sample}-garment sample; failures"
            " cannot exceed the sample"
        )
    programme = programme_row(db, programme_code)
    require_active_row(programme, "cold-chain programme", programme_code)
    require_second_person(
        actor, str(programme["created_by"]), f"inspecting programme {programme_code}"
    )
    fail_bps = ratio_bps(failed, sample)
    create_coded(
        db,
        actor,
        "depot_cold_inspections",
        "depot_cold_inspection",
        "cold inspection",
        {
            "code": v.require_code(code, "cold inspection code"),
            "programme_id": int(programme["id"]),
            "inspected_on": day.isoformat(),
            "sample_count": sample,
            "failed_count": failed,
            "fail_bps": fail_bps,
            "result": "fail" if fail_bps > int(programme["max_fail_bps"]) else "pass",
            "next_due_on": (
                day + timedelta(days=int(programme["inspection_interval_days"]))
            ).isoformat(),
            "inspected_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_inspection(db, code)


def get_inspection(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _INSPECTION_SELECT, code, "cold inspection")


def list_inspections(
    db: Database,
    programme_code: str | None = None,
    result: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, result, ("pass", "fail"))
    return list_select(
        db,
        _INSPECTION_SELECT,
        "x.inspected_on, x.code",
        limit,
        ("p.code", programme_code or None),
        ("x.result", cleaned),
    )
