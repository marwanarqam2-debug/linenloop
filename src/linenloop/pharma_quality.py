"""Deviations and CAPA actions: the loop that closes failures.

A deviation records that something departed from procedure, linked
to a batch and/or a validation protocol, with a severity. Open major
or critical deviations block batch release (see
:mod:`linenloop.pharma_release`). Closing is a second person's act
and a major/critical deviation may not close without a linked CAPA
action. A CAPA action has a synthetic owner code and a due date, is
completed by someone, and verified by a second person -- completion
and verification by the same actor would be marking one's own
homework, so it is refused.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.pharma_batches import get_batch
from linenloop.pharma_common import (
    create_row,
    fetch_coded,
    list_rows,
    move_row_status,
    require_second_person,
    stamp,
)
from linenloop.pharma_validation import get_protocol

SEVERITIES = ("minor", "major", "critical")
SOURCE_KINDS = ("batch", "validation", "test", "manual")
DEVIATION_STATUSES = ("open", "investigating", "closed")
CAPA_STATUSES = ("open", "in_progress", "completed", "verified")
_DEVIATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating", "closed"),
    "investigating": ("closed",),
    "closed": (),
}
_CAPA_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "completed"),
    "in_progress": ("completed",),
    "completed": ("verified",),
    "verified": (),
}
_DEVIATION_SELECT = (
    "SELECT x.*, b.code AS batch_code, pr.code AS protocol_code,"
    " c.code AS capa_code FROM pharma_deviations x"
    " LEFT JOIN pharma_sterilisation_batches b ON b.id = x.batch_id"
    " LEFT JOIN pharma_validation_protocols pr ON pr.id = x.protocol_id"
    " LEFT JOIN pharma_capa_actions c ON c.id = x.capa_id"
)
_CAPA_SELECT = "SELECT x.* FROM pharma_capa_actions x"


@mutation
def add_capa(
    db: Database,
    actor: str,
    code: str,
    title: str,
    owner_code: str,
    due_on: str,
) -> Row:
    code = v.require_code(code, "capa code")
    due = v.parse_date(due_on, "due on")
    create_row(
        db,
        actor,
        "pharma_capa_actions",
        "pharma_capa",
        "capa action",
        {
            "code": code,
            "title": v.require_text(title, "title", 300),
            "owner_code": v.require_code(owner_code, "owner code"),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_capa(db, code)


def get_capa(db: Database, code: str) -> Row:
    return fetch_coded(db, _CAPA_SELECT, code, "capa action")


def list_capa(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, CAPA_STATUSES)
    return list_rows(db, _CAPA_SELECT, "x.due_on, x.code", limit, ("x.status", cleaned))


@mutation
def set_capa_status(db: Database, actor: str, code: str, status: str, on_date: str = "") -> Row:
    """Start, complete, or verify (second person) a CAPA action."""
    capa = get_capa(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "completed":
        day = v.parse_date(on_date, "completed on") if on_date else None
        extra = {"completed_by": actor, "completed_on": day.isoformat() if day else ""}
    if target == "verified":
        require_second_person(actor, str(capa["completed_by"]), "capa verification")
        day = v.parse_date(on_date, "verified on") if on_date else None
        extra = {"verified_by": actor, "verified_on": day.isoformat() if day else ""}
    move_row_status(
        db,
        actor,
        "pharma_capa_actions",
        "pharma_capa",
        "capa action",
        capa,
        status,
        _CAPA_TRANSITIONS,
        extra=extra,
    )
    return get_capa(db, code)


@mutation
def open_deviation(
    db: Database,
    actor: str,
    code: str,
    source_kind: str,
    severity: str,
    description: str,
    opened_on: str,
    batch_code: str = "",
    protocol_code: str = "",
) -> Row:
    code = v.require_code(code, "deviation code")
    source = v.require_choice(source_kind, SOURCE_KINDS, "source kind")
    severity = v.require_choice(severity, SEVERITIES, "severity")
    day = v.parse_date(opened_on, "opened on")
    batch_id = int(get_batch(db, batch_code)["id"]) if batch_code else None
    protocol_id = int(get_protocol(db, protocol_code)["id"]) if protocol_code else None
    if source == "batch" and batch_id is None:
        raise ConflictError("a batch deviation must name its batch")
    if source == "validation" and protocol_id is None:
        raise ConflictError("a validation deviation must name its protocol")
    create_row(
        db,
        actor,
        "pharma_deviations",
        "pharma_deviation",
        "deviation",
        {
            "code": code,
            "source_kind": source,
            "batch_id": batch_id,
            "protocol_id": protocol_id,
            "severity": severity,
            "description": v.require_text(description, "description", 1000),
            "opened_on": day.isoformat(),
            "opened_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_deviation(db, code)


def get_deviation(db: Database, code: str) -> Row:
    return fetch_coded(db, _DEVIATION_SELECT, code, "deviation")


def list_deviations(
    db: Database,
    status: str | None = None,
    severity: str | None = None,
    batch_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, DEVIATION_STATUSES)
    cleaned_severity = v.require_choice(severity, SEVERITIES, "severity") if severity else None
    return list_rows(
        db,
        _DEVIATION_SELECT,
        "x.opened_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.severity", cleaned_severity),
        ("b.code", batch_code or None),
    )


@mutation
def close_deviation(
    db: Database,
    actor: str,
    code: str,
    closed_on: str,
    capa_code: str = "",
) -> Row:
    """Second-person closure; major/critical needs a linked CAPA."""
    deviation = get_deviation(db, code)
    day = v.parse_date(closed_on, "closed on")
    if day.isoformat() < str(deviation["opened_on"]):
        raise ConflictError("closed on is before opened on")
    require_second_person(actor, str(deviation["opened_by"]), "deviation closure")
    capa_id = int(get_capa(db, capa_code)["id"]) if capa_code else deviation["capa_id"]
    if str(deviation["severity"]) in ("major", "critical") and not capa_id:
        raise ConflictError(
            f"{deviation['severity']} deviation {code} may not close without a linked capa action"
        )
    move_row_status(
        db,
        actor,
        "pharma_deviations",
        "pharma_deviation",
        "deviation",
        deviation,
        "closed",
        _DEVIATION_TRANSITIONS,
        extra={"closed_on": day.isoformat(), "closed_by": actor, "capa_id": capa_id},
    )
    return get_deviation(db, code)
