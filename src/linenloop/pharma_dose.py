"""Dosimeter dose evidence for sterilisation batches.

Readings are deci-kGy, one per dosimeter code, recorded only
while the batch is processed; they are the evidence the release
gate later re-checks.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.pharma_batches import get_batch
from linenloop.pharma_common import insert_audited_child, require_dose, stamp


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
