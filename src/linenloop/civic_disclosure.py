"""Freedom-of-information style disclosure packs (metadata only).

A disclosure is a request from an authority with a due date and a
pack of documents behind it. Only metadata travels here -- a
document code, a title, a page count and a classification of
``release``, ``redact`` or ``withhold`` -- never the documents
themselves and never the requester's name, only a coded reference.
Redaction and withholding must state their exemption; release must
not carry one, so the pack cannot quietly claim both. Page totals
and the released share in basis points are recomputed from the
items whenever one is added. The pack moves ``received ->
gathering -> review -> released/refused``; releasing needs review,
at least one item and something actually released, and both
decisions are second-person against whoever logged the request.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    authority_code,
    insert_child_row,
    ratio_bps,
    reference_code,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

DISCLOSURE_STATUSES = ("received", "gathering", "review", "released", "refused")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "received": ("gathering", "refused"),
    "gathering": ("review", "refused"),
    "review": ("released", "refused"),
    "released": (),
    "refused": (),
}
MOVE_KINDS = ("gathering", "review", "released", "refused")
CLASSIFICATIONS = ("release", "redact", "withhold")

_SELECT = "SELECT x.* FROM civic_disclosures x"


@mutation
def add_disclosure(
    db: Database,
    actor: str,
    code: str,
    authority: str,
    requester_ref: str,
    subject: str,
    received_on: str,
    due_on: str,
) -> Row:
    code = v.require_code(code, "disclosure code")
    received = v.parse_date(received_on, "received date")
    due = v.parse_date(due_on, "due date")
    if due < received:
        raise ValidationError(f"disclosure due {due} before it was received {received}")
    create_coded(
        db,
        actor,
        "civic_disclosures",
        "civic_disclosure",
        "disclosure",
        {
            "code": code,
            "authority_code": authority_code(authority),
            "requester_ref": reference_code(requester_ref, "requester reference"),
            "subject": v.require_text(subject, "disclosure subject"),
            "received_on": received.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_disclosure(db, code)


def _disclosure_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "disclosure")


def disclosure_items(db: Database, disclosure_id: int) -> list[Row]:
    return list_child_rows(db, "civic_disclosure_items", "disclosure_id", disclosure_id, 10000)


def get_disclosure(db: Database, code: str) -> Row:
    disclosure = _disclosure_row(db, code)
    disclosure["items"] = disclosure_items(db, int(disclosure["id"]))
    disclosure["item_count"] = len(disclosure["items"])
    return disclosure


def list_disclosures(
    db: Database,
    status: str | None = None,
    authority: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, DISCLOSURE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.due_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.authority_code", authority or None),
    )


def _recompute_pages(db: Database, disclosure_id: int) -> None:
    """Page totals are item sums, never typed in."""
    totals = {"release": 0, "redact": 0, "withhold": 0}
    for item in disclosure_items(db, disclosure_id):
        totals[str(item["classification"])] += int(item["pages"])
    total = sum(totals.values())
    db.execute(
        "UPDATE civic_disclosures SET total_pages = ?, released_pages = ?,"
        " redacted_pages = ?, withheld_pages = ?, release_bps = ? WHERE id = ?",
        (
            total,
            totals["release"],
            totals["redact"],
            totals["withhold"],
            ratio_bps(totals["release"], total),
            disclosure_id,
        ),
    )


@mutation
def add_disclosure_item(
    db: Database,
    actor: str,
    disclosure_code: str,
    document_code: str,
    title: str,
    classification: str,
    pages: int,
    exemption: str = "",
) -> Row:
    document = reference_code(document_code, "document code")
    kind = v.require_choice(classification, CLASSIFICATIONS, "classification")
    page_count = require_count(pages, "pages", 1)
    ground = v.optional_text(exemption, "exemption")
    if kind == "release" and ground:
        raise ValidationError(
            f"document {document} is classified release but carries an exemption;"
            " state one or the other"
        )
    if kind != "release" and not ground:
        raise ValidationError(
            f"document {document} is classified {kind} without an exemption;"
            " redaction and withholding must state their ground"
        )
    disclosure = _disclosure_row(db, disclosure_code)
    if disclosure["status"] in ("released", "refused"):
        raise StateError(
            f"disclosure {disclosure_code} is {disclosure['status']}; its pack is frozen"
        )
    insert_child_row(
        db,
        "civic_disclosure_items",
        {
            "disclosure_id": int(disclosure["id"]),
            "document_code": document,
            "title": v.require_text(title, "document title"),
            "classification": kind,
            "pages": page_count,
            "exemption": ground,
        },
    )
    _recompute_pages(db, int(disclosure["id"]))
    audit_row(
        db,
        actor,
        "civic_disclosure.item_add",
        "civic_disclosure",
        int(disclosure["id"]),
        {"code": disclosure_code, "document_code": document, "classification": kind},
    )
    return get_disclosure(db, disclosure_code)


@mutation
def move_disclosure(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    on: str = "",
    ground: str = "",
) -> Row:
    """Gather, review, release or refuse one disclosure pack."""
    move = v.require_choice(kind, MOVE_KINDS, "disclosure move kind")
    disclosure = _disclosure_row(db, code)
    extra: dict[str, object] = {}
    if move in ("released", "refused"):
        day = v.parse_date(on or "", "decided date").isoformat()
        require_second_person(actor, str(disclosure["created_by"]), f"disclosure {code} decision")
        if move == "released":
            if int(disclosure["total_pages"]) == 0:
                raise ConflictError(
                    f"disclosure {code} has no documents; there is nothing to release"
                )
            if int(disclosure["released_pages"]) == 0:
                raise ConflictError(
                    f"disclosure {code} releases no pages; refuse it with a ground instead"
                )
        else:
            refusal = v.require_text(ground or "", "refusal ground")
            extra["refusal_ground"] = refusal
        extra.update({"decided_by": actor, "decided_on": day})
    move_status(
        db,
        actor,
        "civic_disclosures",
        "civic_disclosure",
        "disclosure",
        disclosure,
        move,
        _TRANSITIONS,
        extra=extra or None,
    )
    return get_disclosure(db, code)
