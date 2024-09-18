"""Disclosure checklist with assessment and sign-off workflow.

Checklist items belong to a report definition and are written by
the operator against their framework reference -- the software
invents no framework requirements. Each report is assessed item by
item: complete needs an evidence note, not-applicable needs a
rationale (the same note field, stated), and sign-off must come
from someone other than the assessor, so preparation and review
stay segregated. Rejecting a sign-off returns the item to
in-progress with the reason kept. A report cannot finalise until
every active item for its definition is signed off.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.esg_common import (
    audit,
    create_row,
    get_row,
    insert_child,
    list_rows,
    stamp,
)
from linenloop.esg_definitions import get_definition
from linenloop.esg_reports import get_report
from linenloop.records import check_transition, record_status_change

_ITEM_SELECT = (
    "SELECT x.*, d.code AS definition_code FROM esg_disclosure_items x"
    " JOIN esg_report_definitions d ON d.id = x.definition_id"
)
ASSESSMENT_STATUSES = ("in_progress", "complete", "not_applicable")
ITEM_STATUSES = ("active", "retired")
_TRANSITIONS = {"active": ("retired",), "retired": ()}


@mutation
def add_disclosure_item(
    db: Database,
    actor: str,
    code: str,
    definition_code: str,
    framework_ref: str,
    requirement: str,
    guidance: str = "",
) -> Row:
    code = v.require_code(code, "disclosure item code")
    definition = get_definition(db, definition_code)
    create_row(
        db,
        actor,
        "esg_disclosure_items",
        "esg_disclosure_item",
        "disclosure item",
        {
            "code": code,
            "definition_id": int(definition["id"]),
            "framework_ref": v.require_text(framework_ref, "framework reference"),
            "requirement": v.require_text(requirement, "requirement", 2000),
            "guidance": v.optional_text(guidance, "guidance", 2000),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "definition": definition_code},
    )
    return get_disclosure_item(db, code)


def get_disclosure_item(db: Database, code: str) -> Row:
    return get_row(db, _ITEM_SELECT, code, "disclosure item")


def list_disclosure_items(
    db: Database,
    definition_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ITEM_STATUSES)
    return list_rows(
        db,
        _ITEM_SELECT,
        "x.code",
        limit,
        ("d.code", definition_code),
        ("x.status", cleaned),
    )


@mutation
def retire_disclosure_item(db: Database, actor: str, code: str) -> Row:
    row = get_disclosure_item(db, code)
    check_transition(str(row["status"]), "retired", _TRANSITIONS, "disclosure item", code)
    record_status_change(
        db, actor, "esg_disclosure_items", "esg_disclosure_item", code, row, "retired"
    )
    return get_disclosure_item(db, code)


def checklist(db: Database, report_code: str) -> dict[str, Any]:
    """Every active item for the report's definition, with its assessment."""
    report = get_report(db, report_code)
    rows = db.query(
        "SELECT i.code AS item_code, i.framework_ref, i.requirement,"
        " COALESCE(a.status, 'not_started') AS status,"
        " COALESCE(a.evidence_note, '') AS evidence_note,"
        " COALESCE(a.assessed_by, '') AS assessed_by,"
        " COALESCE(a.assessed_on, '') AS assessed_on,"
        " COALESCE(a.signoff_status, 'pending') AS signoff_status,"
        " COALESCE(a.signed_by, '') AS signed_by,"
        " COALESCE(a.signed_on, '') AS signed_on,"
        " COALESCE(a.rejection_reason, '') AS rejection_reason"
        " FROM esg_disclosure_items i"
        " LEFT JOIN esg_disclosure_assessments a"
        " ON a.item_id = i.id AND a.report_id = ?"
        " WHERE i.definition_id = ? AND i.status = 'active' ORDER BY i.code",
        (report["id"], report["definition_id"]),
    )
    signed = sum(1 for row in rows if row["signoff_status"] == "signed")
    return {
        "report_code": report_code,
        "definition_code": report["definition_code"],
        "items": rows,
        "items_total": len(rows),
        "items_signed": signed,
        "complete": bool(rows) and signed == len(rows),
    }


def _assessment(db: Database, report: Row, item: Row) -> Row | None:
    return db.query_one(
        "SELECT * FROM esg_disclosure_assessments WHERE report_id = ? AND item_id = ?",
        (report["id"], item["id"]),
    )


def _item_for_report(db: Database, report: Row, item_code: str) -> Row:
    item = get_disclosure_item(db, item_code)
    if int(item["definition_id"]) != int(report["definition_id"]):
        raise ConflictError(
            f"disclosure item {item_code} belongs to {item['definition_code']}, "
            f"not {report['definition_code']}"
        )
    if item["status"] != "active":
        raise StateError(f"disclosure item {item_code} is retired")
    return item


@mutation
def assess_disclosure(
    db: Database,
    actor: str,
    report_code: str,
    item_code: str,
    status: str,
    evidence_note: str,
    on: str,
) -> dict[str, Any]:
    """Assess one item; complete/not-applicable need a stated note.

    Re-assessing a signed item is refused: the sign-off attests to
    the assessment as it stood, so changing it means a rejection
    first, keeping the trail honest.
    """
    status = v.require_choice(status, ASSESSMENT_STATUSES, "assessment status")
    note = v.optional_text(evidence_note, "evidence note", 2000)
    if status in ("complete", "not_applicable") and not note:
        label = "evidence note" if status == "complete" else "not-applicable rationale"
        raise ConflictError(f"a {status} assessment needs its {label}")
    report = get_report(db, report_code)
    item = _item_for_report(db, report, item_code)
    existing = _assessment(db, report, item)
    if existing and existing["signoff_status"] == "signed":
        raise StateError(
            f"disclosure item {item_code} is signed off; reject it before re-assessing"
        )
    assessed_on = v.parse_date(on, "assessed date").isoformat()
    if existing:
        db.execute(
            "UPDATE esg_disclosure_assessments SET status = ?, evidence_note = ?,"
            " assessed_by = ?, assessed_on = ?, signoff_status = 'pending',"
            " signed_by = '', signed_on = '' WHERE id = ?",
            (status, note, actor, assessed_on, existing["id"]),
        )
        row_id = int(existing["id"])
    else:
        row_id = insert_child(
            db,
            "esg_disclosure_assessments",
            {
                "report_id": int(report["id"]),
                "item_id": int(item["id"]),
                "status": status,
                "evidence_note": note,
                "assessed_by": actor,
                "assessed_on": assessed_on,
                "signoff_status": "pending",
            },
        )
    audit(
        db,
        actor,
        "esg_disclosure.assess",
        "esg_disclosure_assessment",
        row_id,
        {"report": report_code, "item": item_code, "status": status},
    )
    return checklist(db, report_code)


@mutation
def signoff_disclosure(
    db: Database, actor: str, report_code: str, item_code: str, on: str
) -> dict[str, Any]:
    """Sign off a complete/not-applicable assessment; not your own work."""
    report = get_report(db, report_code)
    item = _item_for_report(db, report, item_code)
    existing = _assessment(db, report, item)
    if existing is None or existing["status"] not in ("complete", "not_applicable"):
        raise ConflictError(
            f"disclosure item {item_code} is not complete or not-applicable; assess it first"
        )
    if existing["signoff_status"] == "signed":
        raise StateError(f"disclosure item {item_code} is already signed off")
    if str(existing["assessed_by"]) == actor:
        raise ConflictError("sign-off must come from someone other than the assessor")
    signed_on = v.parse_date(on, "signed date").isoformat()
    db.execute(
        "UPDATE esg_disclosure_assessments SET signoff_status = 'signed',"
        " signed_by = ?, signed_on = ?, rejection_reason = '' WHERE id = ?",
        (actor, signed_on, existing["id"]),
    )
    audit(
        db,
        actor,
        "esg_disclosure.signoff",
        "esg_disclosure_assessment",
        int(existing["id"]),
        {"report": report_code, "item": item_code},
    )
    return checklist(db, report_code)


@mutation
def reject_disclosure(
    db: Database, actor: str, report_code: str, item_code: str, reason: str
) -> dict[str, Any]:
    """Reject an assessment back to in-progress, reason kept on record."""
    reason = v.require_text(reason, "rejection reason", 2000)
    report = get_report(db, report_code)
    item = _item_for_report(db, report, item_code)
    existing = _assessment(db, report, item)
    if existing is None:
        raise ConflictError(f"disclosure item {item_code} has no assessment to reject")
    db.execute(
        "UPDATE esg_disclosure_assessments SET status = 'in_progress',"
        " signoff_status = 'rejected', signed_by = '', signed_on = '',"
        " rejection_reason = ? WHERE id = ?",
        (reason, existing["id"]),
    )
    audit(
        db,
        actor,
        "esg_disclosure.reject",
        "esg_disclosure_assessment",
        int(existing["id"]),
        {"report": report_code, "item": item_code, "reason": reason},
    )
    return checklist(db, report_code)
