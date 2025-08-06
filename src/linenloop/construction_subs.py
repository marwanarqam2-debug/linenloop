"""Subcontractor laundry: who washes the overflow, at what rate.

A subcontractor states a daily piece capacity, a per-piece rate, a
retention held back from settlement and the defect rate the plant
will tolerate before quality deductions bite. A batch sends whole
pieces of one soil class from one site, snapshots the rate, and
must fit the subcontractor's capacity over its window -- overflow
that cannot physically be washed is refused at send, not
discovered at the due date. Returns state what came back and what
was rejected on arrival; quality checking and settlement live in
:mod:`linenloop.construction_sub_settle`.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.construction_common import (
    SOIL_CLASSES,
    audit_row,
    create_row,
    fetch_coded,
    list_rows,
    require_bps,
    require_cents,
    require_count,
    require_soil,
    stamp,
)
from linenloop.construction_sites import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError

SUB_STATUSES = ("active", "suspended", "retired")
BATCH_STATUSES = ("sent", "returned", "checked", "settled", "cancelled")

_SUB_SELECT = "SELECT x.* FROM construction_subcontractors x"
_BATCH_SELECT = (
    "SELECT x.*, sub.code AS subcontractor_code, s.code AS site_code"
    " FROM construction_sub_batches x"
    " JOIN construction_subcontractors sub ON sub.id = x.subcontractor_id"
    " JOIN construction_sites s ON s.id = x.site_id"
)


@mutation
def add_subcontractor(
    db: Database,
    actor: str,
    code: str,
    name: str,
    capacity_pieces_per_day: int,
    rate_cents_per_piece: int,
    *,
    speciality: str = "general",
    retention_bps: int = 0,
    quality_threshold_bps: int = 500,
) -> Row:
    code = v.require_code(code, "subcontractor code")
    if speciality != "general":
        speciality = require_soil(speciality)
    create_row(
        db,
        actor,
        "construction_subcontractors",
        "construction_subcontractor",
        "subcontractor",
        {
            "code": code,
            "name": v.require_text(name, "subcontractor name"),
            "speciality": speciality,
            "capacity_pieces_per_day": require_count(
                capacity_pieces_per_day, "capacity pieces per day", 1
            ),
            "rate_cents_per_piece": require_cents(rate_cents_per_piece, "rate cents per piece", 1),
            "retention_bps": require_bps(retention_bps, "retention bps", 5000),
            "quality_threshold_bps": require_bps(quality_threshold_bps, "quality threshold bps"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_subcontractor(db, code)


def get_subcontractor(db: Database, code: str) -> Row:
    return fetch_coded(db, _SUB_SELECT, code, "subcontractor")


def list_subcontractors(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, SUB_STATUSES)
    return list_rows(db, _SUB_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def send_batch(
    db: Database,
    actor: str,
    code: str,
    subcontractor_code: str,
    site_code: str,
    pieces: int,
    sent_on: str,
    due_on: str,
    *,
    soil_class: str = "standard",
) -> Row:
    code = v.require_code(code, "subcontract batch code")
    sent = v.parse_date(sent_on, "batch sent date")
    due = v.parse_date(due_on, "batch due date")
    if due < sent:
        raise ValidationError("batch due date must not be before its sent date")
    count = require_count(pieces, "batch pieces", 1)
    soil = require_soil(soil_class)
    sub = get_subcontractor(db, subcontractor_code)
    if str(sub["status"]) != "active":
        raise ConflictError(f"subcontractor {subcontractor_code} is {sub['status']}, not active")
    if str(sub["speciality"]) not in ("general", soil) and soil == "contaminated":
        raise ConflictError(
            f"subcontractor {subcontractor_code} speciality is"
            f" {sub['speciality']}; contaminated batches need a contaminated"
            " or general speciality"
        )
    site = get_site(db, site_code)
    if str(site["status"]) != "active":
        raise ConflictError(f"construction site {site_code} is {site['status']}, not active")
    window_days = (due - sent).days + 1
    capacity = int(sub["capacity_pieces_per_day"]) * window_days
    if count > capacity:
        raise ConflictError(
            f"batch of {count} pieces exceeds subcontractor"
            f" {subcontractor_code} capacity {capacity} over {window_days} day(s)"
        )
    create_row(
        db,
        actor,
        "construction_sub_batches",
        "construction_sub_batch",
        "subcontract batch",
        {
            "code": code,
            "subcontractor_id": int(sub["id"]),
            "site_id": int(site["id"]),
            "pieces": count,
            "soil_class": soil,
            "rate_cents_per_piece": int(sub["rate_cents_per_piece"]),
            "sent_on": sent.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_batch(db, code)


def get_batch(db: Database, code: str) -> Row:
    return fetch_coded(db, _BATCH_SELECT, code, "subcontract batch")


def list_batches(
    db: Database,
    status: str | None = None,
    subcontractor_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BATCH_STATUSES)
    return list_rows(
        db,
        _BATCH_SELECT,
        "x.sent_on, x.code",
        limit,
        ("x.status", cleaned),
        ("sub.code", subcontractor_code or None),
    )


@mutation
def return_batch(
    db: Database,
    actor: str,
    code: str,
    returned_on: str,
    returned_pieces: int,
    *,
    rejected_pieces: int = 0,
) -> Row:
    day = v.parse_date(returned_on, "batch return date")
    returned = require_count(returned_pieces, "returned pieces", 0)
    rejected = require_count(rejected_pieces, "rejected pieces", 0)
    batch = get_batch(db, code)
    if str(batch["status"]) != "sent":
        raise StateError(f"subcontract batch {code} is {batch['status']}; it is not out")
    if day < date.fromisoformat(str(batch["sent_on"])):
        raise ValidationError("batch return date must not be before its sent date")
    if returned > int(batch["pieces"]):
        raise ConflictError(
            f"subcontract batch {code} sent {batch['pieces']} pieces; cannot return {returned}"
        )
    if rejected > returned:
        raise ValidationError("rejected pieces must not exceed returned pieces")
    db.execute(
        "UPDATE construction_sub_batches SET status = 'returned',"
        " returned_on = ?, returned_pieces = ?, rejected_pieces = ?,"
        " accepted_pieces = ? WHERE id = ?",
        (day.isoformat(), returned, rejected, returned - rejected, batch["id"]),
    )
    audit_row(
        db,
        actor,
        "construction_sub_batch.return",
        "construction_sub_batch",
        int(batch["id"]),
        {
            "code": code,
            "returned_pieces": returned,
            "rejected_pieces": rejected,
            "accepted_pieces": returned - rejected,
        },
    )
    return get_batch(db, code)


# Soil vocabulary re-exported for the CLI's help text.
__all__ = [
    "BATCH_STATUSES",
    "SOIL_CLASSES",
    "SUB_STATUSES",
    "add_subcontractor",
    "get_batch",
    "get_subcontractor",
    "list_batches",
    "list_subcontractors",
    "return_batch",
    "send_batch",
]
