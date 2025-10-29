"""Factoring preparation: receivable batches priced for a factor.

A batch is a bundle of invoices offered to a factor at an advance
rate and a fee, both basis points of gross face value. Funding
fixes the economics: advance and fee are each rounded once on the
gross, then apportioned across lines by face value with largest
remainder, so line advances sum to the batch advance and line fees
to the batch fee exactly. A line's reserve is its face less its
advance, so reserves sum to gross less advance by construction.
An invoice may sit in only one live batch -- the same receivable
cannot be sold twice. Collections are recorded per line against
face value; settlement lives in :mod:`linenloop.capital_settlement`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import (
    allocate_exact,
    bps_share,
    customer_code,
    insert_child_row,
    invoice_code,
    require_bps,
    require_cents,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    check_transition,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

RECOURSE_KINDS = ("recourse", "non_recourse")
BATCH_STATUSES = ("draft", "funded", "settled", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("funded", "cancelled"),
    "funded": ("settled",),
    "settled": (),
    "cancelled": (),
}
MAX_FEE_BPS = 5000

_SELECT = "SELECT x.* FROM capital_factor_batches x"


@mutation
def add_batch(
    db: Database,
    actor: str,
    code: str,
    factor_name: str,
    recourse_kind: str,
    advance_bps: int,
    fee_bps: int = 0,
) -> Row:
    code = v.require_code(code, "factor batch code")
    kind = v.require_choice(recourse_kind, RECOURSE_KINDS, "recourse kind")
    advance = require_bps(advance_bps, "advance bps")
    if advance == 0:
        raise ValidationError("advance bps must be at least 1: a 0% advance funds nothing")
    fee = v.require_strict_int(fee_bps, "fee bps", 0, MAX_FEE_BPS)
    if advance + fee > 10000:
        raise ValidationError(
            f"advance bps {advance} plus fee bps {fee} exceeds 10000;"
            " the reserve could never cover the fee"
        )
    create_coded(
        db,
        actor,
        "capital_factor_batches",
        "capital_factor_batch",
        "factor batch",
        {
            "code": code,
            "factor_name": v.require_text(factor_name, "factor name"),
            "recourse_kind": kind,
            "advance_bps": advance,
            "fee_bps": fee,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_batch(db, code)


def _batch_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "factor batch")


def batch_lines(db: Database, batch_id: int, limit: int = 10000) -> list[Row]:
    return list_child_rows(db, "capital_factor_lines", "batch_id", batch_id, limit)


def get_batch(db: Database, code: str) -> Row:
    batch = _batch_row(db, code)
    batch["lines"] = batch_lines(db, int(batch["id"]))
    return batch


def list_batches(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, BATCH_STATUSES)
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))


def _require_draft(batch: Row, code: str, what: str) -> None:
    if batch["status"] != "draft":
        raise StateError(f"factor batch {code} is {batch['status']}; {what} needs a draft batch")


@mutation
def add_line(
    db: Database,
    actor: str,
    batch_code: str,
    invoice: str,
    customer: str,
    face_cents: int,
    due_on: str,
) -> Row:
    invoice = invoice_code(invoice)
    customer = customer_code(customer)
    face = require_cents(face_cents, "face cents", 1)
    due = v.parse_date(due_on, "due on").isoformat()
    batch = _batch_row(db, batch_code)
    _require_draft(batch, batch_code, "adding lines")
    live = db.query_one(
        "SELECT b.code AS batch_code FROM capital_factor_lines l"
        " JOIN capital_factor_batches b ON b.id = l.batch_id"
        " WHERE l.invoice_code = ? AND b.status IN ('draft', 'funded')",
        (invoice,),
    )
    if live:
        raise ConflictError(
            f"invoice {invoice} already sits in live factor batch {live['batch_code']};"
            " a receivable cannot be sold twice"
        )
    insert_child_row(
        db,
        "capital_factor_lines",
        {
            "batch_id": int(batch["id"]),
            "invoice_code": invoice,
            "customer_code": customer,
            "face_cents": face,
            "due_on": due,
        },
    )
    db.execute(
        "UPDATE capital_factor_batches SET gross_cents = gross_cents + ? WHERE id = ?",
        (face, batch["id"]),
    )
    audit_row(
        db,
        actor,
        "capital_factor_batch.line_add",
        "capital_factor_batch",
        int(batch["id"]),
        {"code": batch_code, "invoice_code": invoice, "face_cents": face},
    )
    return get_batch(db, batch_code)


@mutation
def fund_batch(db: Database, actor: str, code: str, on: str) -> Row:
    """Fix advance/fee/reserve on the gross and apportion to lines."""
    day = v.parse_date(on, "funded on").isoformat()
    batch = _batch_row(db, code)
    check_transition(str(batch["status"]), "funded", _TRANSITIONS, "factor batch", code)
    lines = batch_lines(db, int(batch["id"]))
    if not lines:
        raise StateError(f"factor batch {code} has no lines; there is nothing to fund")
    gross = sum(int(line["face_cents"]) for line in lines)
    advance = bps_share(gross, int(batch["advance_bps"]))
    fee = bps_share(gross, int(batch["fee_bps"]))
    weights = [(str(line["invoice_code"]), int(line["face_cents"])) for line in lines]
    advances = allocate_exact(advance, weights) if advance else {k: 0 for k, _ in weights}
    fees = allocate_exact(fee, weights) if fee else {k: 0 for k, _ in weights}
    for line in lines:
        line_advance = advances[str(line["invoice_code"])]
        db.execute(
            "UPDATE capital_factor_lines SET advance_cents = ?, fee_cents = ?,"
            " reserve_cents = ? WHERE id = ?",
            (
                line_advance,
                fees[str(line["invoice_code"])],
                int(line["face_cents"]) - line_advance,
                line["id"],
            ),
        )
    db.execute(
        "UPDATE capital_factor_batches SET gross_cents = ?, advance_cents = ?,"
        " fee_cents = ?, reserve_cents = ? WHERE id = ?",
        (gross, advance, fee, gross - advance, batch["id"]),
    )
    move_status(
        db,
        actor,
        "capital_factor_batches",
        "capital_factor_batch",
        "factor batch",
        batch,
        "funded",
        _TRANSITIONS,
        {"code": code, "gross_cents": gross, "advance_cents": advance, "fee_cents": fee},
        extra={"funded_on": day, "funded_by": actor},
    )
    return get_batch(db, code)


@mutation
def record_collection(
    db: Database, actor: str, batch_code: str, invoice: str, amount_cents: int, on: str
) -> Row:
    """Record cash collected against one line, capped at face."""
    v.parse_date(on, "collected on")
    invoice = invoice_code(invoice)
    amount = require_cents(amount_cents, "collected cents", 1)
    batch = _batch_row(db, batch_code)
    if batch["status"] != "funded":
        raise StateError(
            f"factor batch {batch_code} is {batch['status']}; collections need a funded batch"
        )
    line = db.query_one(
        "SELECT * FROM capital_factor_lines WHERE batch_id = ? AND invoice_code = ?",
        (batch["id"], invoice),
    )
    if line is None:
        raise StateError(f"invoice {invoice} is not a line of factor batch {batch_code}")
    collected = int(line["collected_cents"]) + amount
    if collected > int(line["face_cents"]):
        raise ValidationError(
            f"collection would total {collected} cents, more than the"
            f" {line['face_cents']} cent face of invoice {invoice}"
        )
    status = "collected" if collected == int(line["face_cents"]) else "part_collected"
    db.execute(
        "UPDATE capital_factor_lines SET collected_cents = ?, status = ? WHERE id = ?",
        (collected, status, line["id"]),
    )
    db.execute(
        "UPDATE capital_factor_batches SET collected_cents = collected_cents + ? WHERE id = ?",
        (amount, batch["id"]),
    )
    audit_row(
        db,
        actor,
        "capital_factor_batch.collect",
        "capital_factor_batch",
        int(batch["id"]),
        {"code": batch_code, "invoice_code": invoice, "amount_cents": amount, "on": on},
    )
    return get_batch(db, batch_code)


@mutation
def cancel_batch(db: Database, actor: str, code: str, on: str) -> Row:
    v.parse_date(on, "cancelled on")
    batch = _batch_row(db, code)
    move_status(
        db,
        actor,
        "capital_factor_batches",
        "capital_factor_batch",
        "factor batch",
        batch,
        "cancelled",
        _TRANSITIONS,
    )
    return get_batch(db, code)
