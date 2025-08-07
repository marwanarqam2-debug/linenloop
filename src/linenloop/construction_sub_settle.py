"""Quality checks and subcontractor settlement, to the cent.

A returned batch is sampled once: defects over sample is the defect
rate in basis points, and the verdict is pass at or under the
subcontractor's threshold. Settlement pays accepted pieces at the
snapshotted rate, deducts the excess defect rate over threshold
(capped at half the gross) as a quality deduction, then holds the
retention basis points of what remains -- gross, deduction,
retention and net always reconcile exactly. The settler may be
neither the batch's creator nor its checker.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.construction_common import (
    audit_row,
    bps_share,
    create_row,
    fetch_coded,
    ratio_bps,
    require_count,
    require_segregated,
    stamp,
)
from linenloop.construction_subs import get_batch, get_subcontractor
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError

_SELECT = (
    "SELECT x.*, b.code AS batch_code FROM construction_sub_checks x"
    " JOIN construction_sub_batches b ON b.id = x.batch_id"
)
MAX_DEDUCTION_BPS = 5000


@mutation
def check_batch(
    db: Database,
    actor: str,
    code: str,
    batch_code: str,
    sample_pieces: int,
    defects: int,
    checked_on: str,
    checker: str,
    *,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "quality check code")
    day = v.parse_date(checked_on, "quality check date")
    sample = require_count(sample_pieces, "sample pieces", 1)
    defect_count = require_count(defects, "defects", 0)
    if defect_count > sample:
        raise ValidationError("defects must not exceed the sample")
    batch = get_batch(db, batch_code)
    if str(batch["status"]) != "returned":
        raise StateError(
            f"subcontract batch {batch_code} is {batch['status']};"
            " a quality check needs a returned batch"
        )
    if sample > int(batch["returned_pieces"]):
        raise ValidationError(
            f"sample of {sample} exceeds the {batch['returned_pieces']} returned pieces"
        )
    if day < date.fromisoformat(str(batch["returned_on"])):
        raise ValidationError("quality check date must not be before the return date")
    sub = get_subcontractor(db, str(batch["subcontractor_code"]))
    defect_bps = ratio_bps(defect_count, sample)
    verdict = "pass" if defect_bps <= int(sub["quality_threshold_bps"]) else "fail"
    create_row(
        db,
        actor,
        "construction_sub_checks",
        "construction_sub_check",
        "quality check",
        {
            "code": code,
            "batch_id": int(batch["id"]),
            "sample_pieces": sample,
            "defects": defect_count,
            "defect_bps": defect_bps,
            "verdict": verdict,
            "checked_on": day.isoformat(),
            "checker": v.require_text(checker, "checker", 100),
            "notes": v.optional_text(notes, "quality check notes"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE construction_sub_batches SET status = 'checked', defect_bps = ? WHERE id = ?",
        (defect_bps, batch["id"]),
    )
    audit_row(
        db,
        actor,
        "construction_sub_batch.check",
        "construction_sub_batch",
        int(batch["id"]),
        {"code": batch_code, "check": code, "defect_bps": defect_bps, "verdict": verdict},
    )
    return fetch_coded(db, _SELECT, code, "quality check")


@mutation
def settle_batch(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "settlement date")
    batch = get_batch(db, code)
    if str(batch["status"]) != "checked":
        raise StateError(
            f"subcontract batch {code} is {batch['status']}; settlement needs a checked batch"
        )
    check = db.query_one(
        "SELECT checker FROM construction_sub_checks WHERE batch_id = ?",
        (batch["id"],),
    )
    require_segregated(
        actor,
        str(batch["created_by"]),
        str(check["checker"]) if check else "",
        what="settle",
    )
    sub = get_subcontractor(db, str(batch["subcontractor_code"]))
    gross = int(batch["accepted_pieces"]) * int(batch["rate_cents_per_piece"])
    excess_bps = max(0, int(batch["defect_bps"]) - int(sub["quality_threshold_bps"]))
    deduction = bps_share(gross, min(MAX_DEDUCTION_BPS, excess_bps))
    retention = bps_share(gross - deduction, int(sub["retention_bps"]))
    net = gross - deduction - retention
    db.execute(
        "UPDATE construction_sub_batches SET status = 'settled',"
        " gross_cents = ?, deduction_cents = ?, retention_cents = ?,"
        " net_cents = ?, settled_by = ?, settled_on = ? WHERE id = ?",
        (gross, deduction, retention, net, actor, day.isoformat(), batch["id"]),
    )
    audit_row(
        db,
        actor,
        "construction_sub_batch.settle",
        "construction_sub_batch",
        int(batch["id"]),
        {
            "code": code,
            "gross_cents": gross,
            "deduction_cents": deduction,
            "retention_cents": retention,
            "net_cents": net,
        },
    )
    return get_batch(db, code)
