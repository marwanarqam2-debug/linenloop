"""Paint-shop lint-free garments and wash validation.

A paint finish records every fibre the booth crew shed, so
paint-shop garments are washed as a validated batch, not with the
general laundry. Each batch names its plant, its paint line and
the line's contamination class, and carries particle readings
taken after the wash. The verdict is exact and unforgiving: the
worst reading must sit at or under the class ceiling (class 1,
the final-coat booth, allows 100 particles; class 2, 500; class
3, 2000) -- a good mean does not rescue one lint-heavy garment.
Validation is a second-person act: whoever washed the batch does
not certify it. A rejected batch is rewashed as a new batch; the
failed record stands.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.factory_common import (
    PAINT_PARTICLE_LIMITS,
    insert_child_row,
    ratio_bps,
    require_count,
    require_second_person,
    round_div,
    stamp,
)
from linenloop.factory_plants import get_line, require_active_plant
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select

PAINT_STATUSES = ("recorded", "validated", "rejected")

_SELECT = (
    "SELECT x.*, p.code AS plant_code, l.code AS line_code FROM factory_paint_batches x"
    " JOIN factory_plants p ON p.id = x.plant_id"
    " JOIN factory_lines l ON l.id = x.line_id"
)


@mutation
def add_paint_batch(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    line_code: str,
    garment_count: int,
    particles: list[int],
    washed_on: str,
    wash_temp_c: int = 60,
) -> Row:
    code = v.require_code(code, "paint batch code")
    washed = v.parse_date(washed_on, "washed on")
    count = require_count(garment_count, "garment count", 1, 100000)
    readings = [require_count(value, "particle reading") for value in particles]
    if not readings:
        raise ValidationError("a paint batch needs at least one particle reading")
    if len(readings) > count:
        raise ValidationError("more particle readings than garments in the batch")
    temp = require_count(wash_temp_c, "wash temperature C", 20, 95)
    plant = require_active_plant(db, plant_code)
    line = get_line(db, line_code)
    if int(line["plant_id"]) != int(plant["id"]):
        raise ValidationError(f"line {line_code} belongs to a different plant")
    if line["line_kind"] != "paint":
        raise ValidationError(f"line {line_code} is a {line['line_kind']} line, not paint")
    if line["status"] != "active":
        raise StateError(f"line {line_code} is {line['status']}; batches need it active")
    klass = str(line["zone_class"])
    limit = PAINT_PARTICLE_LIMITS[klass]
    worst = max(readings)
    batch_id = create_coded(
        db,
        actor,
        "factory_paint_batches",
        "factory_paint_batch",
        "paint batch",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "line_id": int(line["id"]),
            "contamination_class": klass,
            "garment_count": count,
            "particle_limit": limit,
            "reading_count": len(readings),
            "sum_particles": sum(readings),
            "max_particles": worst,
            "wash_temp_c": temp,
            "verdict": "pass" if worst <= limit else "fail",
            "washed_on": washed.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    for position, value in enumerate(readings, start=1):
        insert_child_row(
            db,
            "factory_paint_readings",
            {"batch_id": batch_id, "position": position, "particles": value},
        )
    return get_paint_batch(db, code)


def get_paint_batch(db: Database, code: str) -> Row:
    batch = fetch_coded_row(db, _SELECT, code, "paint batch")
    batch["readings"] = [
        int(row["particles"])
        for row in db.query(
            "SELECT particles FROM factory_paint_readings WHERE batch_id = ? ORDER BY position",
            (batch["id"],),
        )
    ]
    batch["mean_particles"] = round_div(int(batch["sum_particles"]), int(batch["reading_count"]))
    return batch


def list_paint_batches(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PAINT_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.washed_on, x.code",
        limit,
        ("p.code", plant_code or None),
        ("x.status", cleaned),
    )


@mutation
def validate_paint_batch(db: Database, actor: str, code: str, on: str) -> Row:
    """Second-person validation: pass validates, fail rejects."""
    batch = fetch_coded_row(db, _SELECT, code, "paint batch")
    if batch["status"] != "recorded":
        raise StateError(f"paint batch {code} is {batch['status']}; it cannot be validated")
    require_second_person(actor, str(batch["created_by"]), f"paint batch {code} validation")
    day = v.parse_date(on, "validated on")
    if day < v.parse_date(str(batch["washed_on"]), "washed on"):
        raise ValidationError("a batch cannot be validated before it was washed")
    status = "validated" if batch["verdict"] == "pass" else "rejected"
    db.execute(
        "UPDATE factory_paint_batches SET status = ?, validated_by = ?, validated_on = ?"
        " WHERE id = ?",
        (status, actor, day.isoformat(), batch["id"]),
    )
    audit_row(
        db,
        actor,
        "factory_paint_batch.validate",
        "factory_paint_batch",
        int(batch["id"]),
        {"code": code, "verdict": batch["verdict"], "status": status},
    )
    return get_paint_batch(db, code)


def paint_pass_rate(db: Database, plant_code: str, period_start: str, period_end: str) -> Row:
    """Batches, garments and pass rate in a period, exact bps."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS batches, COALESCE(SUM(x.garment_count), 0) AS garments,"
        " COALESCE(SUM(CASE WHEN x.verdict = 'pass' THEN 1 ELSE 0 END), 0) AS passed,"
        " COALESCE(SUM(CASE WHEN x.status = 'rejected' THEN 1 ELSE 0 END), 0) AS rejected"
        " FROM factory_paint_batches x JOIN factory_plants p ON p.id = x.plant_id"
        " WHERE p.code = ? AND x.washed_on >= ? AND x.washed_on <= ?",
        (plant_code, start.isoformat(), end.isoformat()),
    )
    batches = int(row["batches"]) if row else 0
    passed = int(row["passed"]) if row else 0
    return {
        "plant_code": plant_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "batches": batches,
        "garments": int(row["garments"]) if row else 0,
        "passed": passed,
        "rejected": int(row["rejected"]) if row else 0,
        "pass_bps": ratio_bps(passed, batches),
    }
