"""Bioburden/endotoxin results and out-of-spec investigations.

A result is a whole scaled value against a whole limit (CFU for
bioburden, milli-EU per device for endotoxin, counts for particle
and microbial, growth units for sterility): pass at or below the
limit, fail above it, derived never entered. A passing result above
the alert share of its limit (80% by default) is flagged ``alert``
so trending sees it before it becomes a failure. A failing result
opens an out-of-spec investigation; only that investigation can
invalidate the result (laboratory error, closed by a second person),
and a confirmed failure stays on record blocking release. Retests
are new samples, never edits.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.pharma_batches import get_batch
from linenloop.pharma_common import (
    TEST_KINDS,
    bps_share,
    create_row,
    fetch_coded,
    list_rows,
    require_bps,
    require_count,
    stamp,
)

TEST_STATUSES = ("recorded", "invalidated")
_SELECT = (
    "SELECT x.*, b.code AS batch_code FROM pharma_test_results x"
    " JOIN pharma_sterilisation_batches b ON b.id = x.batch_id"
)


@mutation
def record_test(
    db: Database,
    actor: str,
    code: str,
    batch_code: str,
    test_kind: str,
    sample_code: str,
    result_value: int,
    limit_value: int,
    tested_on: str,
    lab_code: str,
    alert_bps: int = 8000,
) -> Row:
    code = v.require_code(code, "test result code")
    kind = v.require_choice(test_kind, TEST_KINDS, "test kind")
    sample = v.require_code(sample_code, "sample code")
    result = require_count(result_value, "result value", 0)
    limit = require_count(limit_value, "limit value", 0)
    alert_share = require_bps(alert_bps, "alert bps")
    day = v.parse_date(tested_on, "tested on")
    lab = v.require_code(lab_code, "lab code")
    batch = get_batch(db, batch_code)
    if str(batch["status"]) not in ("processed", "quarantine"):
        raise ConflictError(
            f"batch {batch_code} is {batch['status']}; results are recorded"
            " after processing and before the release decision"
        )
    if batch["processed_on"] and day.isoformat() < str(batch["processed_on"]):
        raise ConflictError("tested on is before the batch was processed")
    duplicate = db.query_one(
        "SELECT code FROM pharma_test_results WHERE batch_id = ?"
        " AND test_kind = ? AND sample_code = ? AND status = 'recorded'",
        (batch["id"], kind, sample),
    )
    if duplicate:
        raise ConflictError(
            f"sample {sample} already has a recorded {kind} result"
            f" ({duplicate['code']}) on batch {batch_code}; a retest is a new sample"
        )
    outcome = "pass" if result <= limit else "fail"
    alert = 1 if limit > 0 and result > bps_share(limit, alert_share) else 0
    create_row(
        db,
        actor,
        "pharma_test_results",
        "pharma_test_result",
        "test result",
        {
            "code": code,
            "batch_id": int(batch["id"]),
            "test_kind": kind,
            "sample_code": sample,
            "result_value": result,
            "limit_value": limit,
            "alert_bps": alert_share,
            "alert": alert,
            "outcome": outcome,
            "tested_on": day.isoformat(),
            "lab_code": lab,
            "created_by": actor,
            "created_at": stamp(),
        },
        {
            "code": code,
            "batch_code": batch_code,
            "test_kind": kind,
            "outcome": outcome,
            "alert": alert,
        },
    )
    return get_test(db, code)


def get_test(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "test result")


def list_tests(
    db: Database,
    batch_code: str | None = None,
    outcome: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, TEST_STATUSES)
    cleaned_outcome = v.require_choice(outcome, ("pass", "fail"), "outcome") if outcome else None
    return list_rows(
        db,
        _SELECT,
        "x.tested_on, x.code",
        limit,
        ("b.code", batch_code or None),
        ("x.outcome", cleaned_outcome),
        ("x.status", cleaned),
    )
