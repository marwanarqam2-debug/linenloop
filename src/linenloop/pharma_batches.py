"""Sterilisation (irradiation) batches and their release gate.

A batch plans a quantity of sets from an active programme at the
programme's price, snapshotted so a later price change never
rewrites a batch. Processing stamps who ran it; dosimeter readings
(deci-kGy, one per dosimeter code) are the dose evidence; submitting
freezes the batch into quarantine once enough dosimeters sit inside
the target dose window. Release is a second person's decision and
re-checks every gate at decision time: dose count and window, the
required bioburden/endotoxin results passing, no open out-of-spec
investigation, no open major or critical deviation, programme still
active. The releaser may be neither the processor nor the submitter.
Rejection likewise needs a second person and a reason.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.pharma_common import (
    MAX_CENTS,
    create_row,
    fetch_coded,
    insert_audited_child,
    list_rows,
    move_row_status,
    ratio_bps,
    require_active_row,
    require_count,
    require_dose,
    resolve_plant,
    round_fraction,
    stamp,
)
from linenloop.pharma_programmes import get_programme

METHODS = ("gamma", "e_beam", "x_ray")
BATCH_STATUSES = ("planned", "processed", "quarantine", "released", "rejected")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("processed", "rejected"),
    "processed": ("quarantine", "rejected"),
    "quarantine": ("released", "rejected"),
    "released": (),
    "rejected": (),
}
_SELECT = (
    "SELECT x.*, pr.code AS programme_code, pr.sterile_required,"
    " pr.status AS programme_status, p.code AS plant_code"
    " FROM pharma_sterilisation_batches x"
    " JOIN pharma_programmes pr ON pr.id = x.programme_id"
    " JOIN plants p ON p.id = x.plant_id"
)


@mutation
def plan_batch(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    method: str,
    quantity_sets: int,
    min_dose_deci_kgy: int,
    max_dose_deci_kgy: int,
    planned_on: str,
    plant_code: str = "",
    required_dosimeters: int = 3,
    shelf_life_days: int = 180,
) -> Row:
    code = v.require_code(code, "batch code")
    method = v.require_choice(method, METHODS, "sterilisation method")
    quantity = require_count(quantity_sets, "quantity sets", 1, 100_000)
    dose_min = require_dose(min_dose_deci_kgy, "minimum dose deci-kgy", 1)
    dose_max = require_dose(max_dose_deci_kgy, "maximum dose deci-kgy", 1)
    if dose_min >= dose_max:
        raise ValidationError(
            f"dose window {dose_min}..{dose_max} deci-kGy is empty; minimum must be below maximum"
        )
    planned = v.parse_date(planned_on, "planned on")
    dosimeters = require_count(required_dosimeters, "required dosimeters", 1, 100)
    shelf = require_count(shelf_life_days, "shelf life days", 1, 3650)
    programme = get_programme(db, programme_code)
    require_active_row(programme, "programme", programme_code)
    plant = (
        resolve_plant(db, plant_code, active=True)
        if plant_code
        else resolve_plant(db, str(programme["plant_code"]), active=True)
    )
    unit_price = int(programme["price_per_set_cents"])
    total = quantity * unit_price
    if total > MAX_CENTS:
        raise ValidationError(f"batch total {total} cents exceeds the ledger bound")
    create_row(
        db,
        actor,
        "pharma_sterilisation_batches",
        "pharma_batch",
        "batch",
        {
            "code": code,
            "programme_id": int(programme["id"]),
            "plant_id": int(plant["id"]),
            "method": method,
            "quantity_sets": quantity,
            "unit_price_cents": unit_price,
            "total_cents": total,
            "min_dose_deci_kgy": dose_min,
            "max_dose_deci_kgy": dose_max,
            "required_dosimeters": dosimeters,
            "shelf_life_days": shelf,
            "planned_on": planned.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_batch(db, code)


def dose_summary(db: Database, batch: Row) -> dict[str, object]:
    """Dosimeter count/min/max/mean/uniformity, exact throughout."""
    row = db.query_one(
        "SELECT COUNT(*) AS n, MIN(dose_deci_kgy) AS lo, MAX(dose_deci_kgy) AS hi,"
        " COALESCE(SUM(dose_deci_kgy), 0) AS total"
        " FROM pharma_dose_records WHERE batch_id = ?",
        (batch["id"],),
    )
    count = int(row["n"]) if row else 0
    if not count or row is None:
        return {
            "dosimeter_count": 0,
            "dose_min_deci_kgy": 0,
            "dose_max_deci_kgy": 0,
            "dose_mean_deci_kgy": 0,
            "dose_uniformity_bps": 0,
            "dose_within_window": False,
        }
    lo, hi, total = int(row["lo"]), int(row["hi"]), int(row["total"])
    return {
        "dosimeter_count": count,
        "dose_min_deci_kgy": lo,
        "dose_max_deci_kgy": hi,
        "dose_mean_deci_kgy": round_fraction(Fraction(total, count)),
        "dose_uniformity_bps": ratio_bps(hi, lo),
        "dose_within_window": (
            lo >= int(batch["min_dose_deci_kgy"]) and hi <= int(batch["max_dose_deci_kgy"])
        ),
    }


def get_batch(db: Database, code: str) -> Row:
    row = fetch_coded(db, _SELECT, code, "batch")
    row.update(dose_summary(db, row))
    row["dose_records"] = db.query(
        "SELECT * FROM pharma_dose_records WHERE batch_id = ?"
        " ORDER BY dose_deci_kgy, dosimeter_code",
        (row["id"],),
    )
    return row


def list_batches(
    db: Database,
    status: str | None = None,
    programme_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BATCH_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.planned_on, x.code",
        limit,
        ("x.status", cleaned),
        ("pr.code", programme_code or None),
    )


@mutation
def process_batch(db: Database, actor: str, code: str, processed_on: str) -> Row:
    batch = get_batch(db, code)
    day = v.parse_date(processed_on, "processed on")
    if day.isoformat() < str(batch["planned_on"]):
        raise ValidationError(f"processed on {day} is before planned on {batch['planned_on']}")
    move_row_status(
        db,
        actor,
        "pharma_sterilisation_batches",
        "pharma_batch",
        "batch",
        batch,
        "processed",
        TRANSITIONS,
        extra={"processed_on": day.isoformat(), "processed_by": actor},
    )
    return get_batch(db, code)


@mutation
def record_dose(
    db: Database,
    actor: str,
    batch_code: str,
    dosimeter_code: str,
    position: str,
    dose_deci_kgy: int,
) -> Row:
    batch = get_batch(db, batch_code)
    if str(batch["status"]) != "processed":
        raise ConflictError(
            f"batch {batch_code} is {batch['status']}; dose readings are"
            " recorded after processing and before submission freezes them"
        )
    dosimeter = v.require_code(dosimeter_code, "dosimeter code")
    dose = require_dose(dose_deci_kgy, "dose deci-kgy", 1)
    existing = db.query_one(
        "SELECT id FROM pharma_dose_records WHERE batch_id = ? AND dosimeter_code = ?",
        (batch["id"], dosimeter),
    )
    if existing:
        raise ConflictError(f"dosimeter {dosimeter} already has a reading on batch {batch_code}")
    insert_audited_child(
        db,
        actor,
        "pharma_dose_records",
        "pharma_batch",
        "pharma_batch.dose",
        int(batch["id"]),
        {
            "batch_id": int(batch["id"]),
            "dosimeter_code": dosimeter,
            "position": v.require_text(position, "position", 100),
            "dose_deci_kgy": dose,
            "recorded_by": actor,
            "created_at": stamp(),
        },
        {"code": batch_code, "dosimeter_code": dosimeter, "dose_deci_kgy": dose},
    )
    return get_batch(db, batch_code)


@mutation
def submit_batch(db: Database, actor: str, code: str, submitted_on: str) -> Row:
    batch = get_batch(db, code)
    day = v.parse_date(submitted_on, "submitted on")
    if batch["processed_on"] and day.isoformat() < str(batch["processed_on"]):
        raise ValidationError("submitted on is before processed on")
    if int(batch["dosimeter_count"]) < int(batch["required_dosimeters"]):
        raise ConflictError(
            f"batch {code} has {batch['dosimeter_count']} dosimeter reading(s),"
            f" {batch['required_dosimeters']} required before submission"
        )
    if not batch["dose_within_window"]:
        raise ConflictError(
            f"batch {code} dose range {batch['dose_min_deci_kgy']}.."
            f"{batch['dose_max_deci_kgy']} deci-kGy sits outside its window"
            f" {batch['min_dose_deci_kgy']}..{batch['max_dose_deci_kgy']}"
        )
    move_row_status(
        db,
        actor,
        "pharma_sterilisation_batches",
        "pharma_batch",
        "batch",
        batch,
        "quarantine",
        TRANSITIONS,
        extra={"submitted_on": day.isoformat(), "submitted_by": actor},
    )
    return get_batch(db, code)
