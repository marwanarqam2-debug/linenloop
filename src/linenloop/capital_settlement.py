"""Factoring settlement reconciliation, exact to the cent.

Settlement closes a funded batch against what was actually
collected. The identity is stated once and holds for both
recourse kinds::

    collected = advance + fee + release - repayment   (recourse)
    collected + factor_loss = advance + fee + release (non-recourse)

The factor advanced ``advance`` and earned ``fee``; collections
beyond that are released to the house. Under recourse a shortfall
below advance-plus-fee is repaid by the house; under non-recourse
the factor absorbs it as its loss and the house owes nothing.
Release and repayment are never both non-zero. Settlement is
second-person against whoever funded the batch, and a batch
settles exactly once.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import ratio_bps, require_second_person
from linenloop.capital_factoring import batch_lines, get_batch
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import move_status, sum_query

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("funded", "cancelled"),
    "funded": ("settled",),
    "settled": (),
    "cancelled": (),
}


@mutation
def settle_batch(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "settled on").isoformat()
    batch = get_batch(db, code)
    if batch["status"] != "funded":
        raise StateError(f"factor batch {code} is {batch['status']}; settlement needs funded")
    require_second_person(actor, str(batch["funded_by"]), f"factor batch {code} settlement")
    lines = batch_lines(db, int(batch["id"]))
    gross = sum(int(line["face_cents"]) for line in lines)
    collected = sum(int(line["collected_cents"]) for line in lines)
    advance, fee = int(batch["advance_cents"]), int(batch["fee_cents"])
    net = collected - advance - fee
    release = max(net, 0)
    repayment = max(-net, 0) if batch["recourse_kind"] == "recourse" else 0
    factor_loss = max(-net, 0) if batch["recourse_kind"] == "non_recourse" else 0
    for line in lines:
        shortfall = int(line["face_cents"]) - int(line["collected_cents"])
        db.execute(
            "UPDATE capital_factor_lines SET shortfall_cents = ? WHERE id = ?",
            (shortfall, line["id"]),
        )
    db.execute(
        "UPDATE capital_factor_batches SET gross_cents = ?, collected_cents = ?,"
        " shortfall_cents = ?, release_cents = ?, repayment_cents = ?,"
        " factor_loss_cents = ? WHERE id = ?",
        (gross, collected, gross - collected, release, repayment, factor_loss, batch["id"]),
    )
    move_status(
        db,
        actor,
        "capital_factor_batches",
        "capital_factor_batch",
        "factor batch",
        batch,
        "settled",
        _TRANSITIONS,
        {
            "code": code,
            "collected_cents": collected,
            "release_cents": release,
            "repayment_cents": repayment,
            "factor_loss_cents": factor_loss,
        },
        extra={"settled_on": day, "settled_by": actor},
    )
    return get_batch(db, code)


def factoring_report(db: Database, period_start: str, period_end: str) -> Row:
    """Funded and settled factoring economics for a period."""
    start, end = v.parse_period(period_start, period_end)
    row = (
        db.query_one(
            "SELECT COUNT(*) AS batches,"
            " COALESCE(SUM(gross_cents), 0) AS gross_cents,"
            " COALESCE(SUM(advance_cents), 0) AS advance_cents,"
            " COALESCE(SUM(fee_cents), 0) AS fee_cents,"
            " COALESCE(SUM(collected_cents), 0) AS collected_cents"
            " FROM capital_factor_batches"
            " WHERE status IN ('funded', 'settled') AND funded_on >= ? AND funded_on <= ?",
            (start.isoformat(), end.isoformat()),
        )
        or {}
    )
    settled = (
        db.query_one(
            "SELECT COUNT(*) AS batches,"
            " COALESCE(SUM(release_cents), 0) AS release_cents,"
            " COALESCE(SUM(repayment_cents), 0) AS repayment_cents,"
            " COALESCE(SUM(factor_loss_cents), 0) AS factor_loss_cents,"
            " COALESCE(SUM(shortfall_cents), 0) AS shortfall_cents"
            " FROM capital_factor_batches"
            " WHERE status = 'settled' AND settled_on >= ? AND settled_on <= ?",
            (start.isoformat(), end.isoformat()),
        )
        or {}
    )
    gross = int(row.get("gross_cents") or 0)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "funded_batches": int(row.get("batches") or 0),
        "gross_cents": gross,
        "advance_cents": int(row.get("advance_cents") or 0),
        "fee_cents": int(row.get("fee_cents") or 0),
        "collected_cents": int(row.get("collected_cents") or 0),
        "collection_bps": ratio_bps(int(row.get("collected_cents") or 0), gross),
        "settled_batches": int(settled.get("batches") or 0),
        "release_cents": int(settled.get("release_cents") or 0),
        "repayment_cents": int(settled.get("repayment_cents") or 0),
        "factor_loss_cents": int(settled.get("factor_loss_cents") or 0),
        "shortfall_cents": int(settled.get("shortfall_cents") or 0),
        "open_advance_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(advance_cents), 0) AS total FROM capital_factor_batches"
            " WHERE status = 'funded'",
            (),
        ),
    }
