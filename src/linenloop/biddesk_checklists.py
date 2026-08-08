"""Submission checklists: deadline management with teeth.

A checklist breaks one submission into owned, dated items --
documents, pricing, compliance evidence, signatures, portal steps
and library sections bound to approved answer versions. Items are
added while the checklist is draft or in progress; a library item
must name a version that is approved and unexpired at the
deadline, and completing it re-checks expiry on the completion
date, so text that goes stale mid-write cannot slip through.
Required items cannot be waived, only done. Ready is a
second-person approval: the preparer never approves their own
submission, every required item must be done, nothing may be
blocked, and pricing and signature items must exist. Submission
is its own act before the deadline with a portal reference; it
moves the opportunity to submitted and records library usage for
every library item in the same transaction, so provenance is
written by the act itself, not remembered afterwards. A checklist
whose deadline passes unsubmitted is marked failed, not deleted.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.biddesk_common import (
    insert_child_row,
    party_code,
    ratio_bps,
)
from linenloop.biddesk_library import require_usable_version
from linenloop.biddesk_opportunities import get_opportunity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

CHECKLIST_STATUSES = ("draft", "in_progress", "ready", "submitted", "failed")
ITEM_KINDS = ("document", "pricing", "compliance", "signature", "portal", "library")
ITEM_STATUSES = ("pending", "done", "waived", "blocked")
_ITEM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("done", "waived", "blocked"),
    "blocked": ("pending", "done"),
    "done": ("pending",),
    "waived": ("pending",),
}
_LIST_SELECT = (
    "SELECT x.*, o.code AS opportunity_code, o.status AS opportunity_stage,"
    " o.sector AS opportunity_sector FROM biddesk_checklists x"
    " JOIN biddesk_opportunities o ON o.id = x.opportunity_id"
)


@mutation
def add_checklist(
    db: Database, actor: str, code: str, opportunity_code: str, deadline_on: str
) -> Row:
    code = v.require_code(code, "checklist code")
    opportunity = get_opportunity(db, opportunity_code)
    if opportunity["status"] not in ("writing", "review"):
        raise StateError(
            f"opportunity {opportunity_code} is {opportunity['status']};"
            " checklists open while writing or reviewing"
        )
    deadline = v.parse_date(deadline_on, "checklist deadline")
    opp_deadline = v.parse_date(str(opportunity["deadline_on"]), "deadline date")
    if deadline > opp_deadline:
        raise ValidationError(
            f"checklist deadline {deadline} is after the tender deadline {opp_deadline}"
        )
    top = db.query_one(
        "SELECT COALESCE(MAX(version_no), 0) AS n FROM biddesk_checklists WHERE opportunity_id = ?",
        (opportunity["id"],),
    )
    create_coded(
        db,
        actor,
        "biddesk_checklists",
        "biddesk_checklist",
        "checklist",
        {
            "code": code,
            "opportunity_id": opportunity["id"],
            "version_no": int(top["n"]) + 1 if top else 1,
            "deadline_on": deadline.isoformat(),
            "prepared_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "opportunity": opportunity_code},
    )
    return get_checklist(db, code)


def get_checklist(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LIST_SELECT, code, "checklist")


def list_checklists(
    db: Database,
    status: str | None = None,
    opportunity_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHECKLIST_STATUSES)
    opportunity = v.require_code(opportunity_code, "opportunity code") if opportunity_code else None
    return list_select(
        db,
        _LIST_SELECT,
        "x.deadline_on, x.code",
        limit,
        ("x.status", cleaned),
        ("o.code", opportunity),
    )


def items_of(db: Database, checklist_id: int) -> list[Row]:
    return db.query(
        "SELECT i.*, ver.code AS version_code, b.code AS block_code"
        " FROM biddesk_checklist_items i"
        " LEFT JOIN biddesk_block_versions ver ON ver.id = i.block_version_id"
        " LEFT JOIN biddesk_blocks b ON b.id = ver.block_id"
        " WHERE i.checklist_id = ? ORDER BY i.position",
        (checklist_id,),
    )


def checklist_detail(db: Database, code: str) -> Row:
    checklist = get_checklist(db, code)
    items = items_of(db, int(checklist["id"]))
    checklist["items"] = items
    required = [row for row in items if int(row["required"])]
    done = [row for row in required if row["status"] == "done"]
    checklist["required_items"] = len(required)
    checklist["required_done"] = len(done)
    checklist["progress_bps"] = ratio_bps(len(done), len(required))
    checklist["blocked_items"] = sum(1 for row in items if row["status"] == "blocked")
    return checklist


@mutation
def add_item(
    db: Database,
    actor: str,
    checklist_code: str,
    title: str,
    kind: str,
    owner: str,
    due_on: str,
    required: bool = True,
    version_code: str = "",
) -> Row:
    checklist = get_checklist(db, checklist_code)
    if checklist["status"] not in ("draft", "in_progress"):
        raise StateError(f"checklist {checklist_code} is {checklist['status']}; items are frozen")
    cleaned_kind = v.require_choice(kind, ITEM_KINDS, "item kind")
    cleaned_title = v.require_text(title, "item title", 200)
    due = v.parse_date(due_on, "item due date")
    deadline = v.parse_date(str(checklist["deadline_on"]), "checklist deadline")
    if due > deadline:
        raise ValidationError(f"item due date {due} is after the deadline {deadline}")
    version_id: int | None = None
    if cleaned_kind == "library":
        if not version_code.strip():
            raise ValidationError("a library item must name its block version")
        version = require_usable_version(
            db, version_code, deadline, str(checklist["opportunity_sector"])
        )
        version_id = int(version["id"])
    elif version_code.strip():
        raise ValidationError("only library items name a block version")
    duplicate = db.query_one(
        "SELECT id FROM biddesk_checklist_items WHERE checklist_id = ? AND title = ?",
        (checklist["id"], cleaned_title),
    )
    if duplicate:
        raise ConflictError(f"checklist {checklist_code} already has item {cleaned_title!r}")
    top = db.query_one(
        "SELECT COALESCE(MAX(position), 0) AS n FROM biddesk_checklist_items"
        " WHERE checklist_id = ?",
        (checklist["id"],),
    )
    row_id = insert_child_row(
        db,
        "biddesk_checklist_items",
        {
            "checklist_id": checklist["id"],
            "position": int(top["n"]) + 1 if top else 1,
            "title": cleaned_title,
            "kind": cleaned_kind,
            "required": 1 if required else 0,
            "block_version_id": version_id,
            "owner": party_code(owner, "owner code"),
            "due_on": due.isoformat(),
        },
    )
    audit_row(
        db,
        actor,
        "biddesk_checklist.item",
        "biddesk_checklist",
        int(checklist["id"]),
        {"code": checklist_code, "title": cleaned_title, "kind": cleaned_kind},
    )
    row = db.query_one("SELECT * FROM biddesk_checklist_items WHERE id = ?", (row_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("checklist item vanished after insert")
    row["checklist_code"] = checklist_code
    return row


@mutation
def move_item(
    db: Database,
    actor: str,
    checklist_code: str,
    title: str,
    status: str,
    on: str = "",
    evidence: str = "",
) -> Row:
    """Move one item by title; done needs a date and evidence."""
    checklist = get_checklist(db, checklist_code)
    if checklist["status"] not in ("draft", "in_progress"):
        raise StateError(f"checklist {checklist_code} is {checklist['status']}; items are frozen")
    target = v.require_choice(status, ITEM_STATUSES, "item status")
    item = db.query_one(
        "SELECT * FROM biddesk_checklist_items WHERE checklist_id = ? AND title = ?",
        (checklist["id"], v.require_text(title, "item title", 200)),
    )
    if item is None:
        raise ValidationError(f"checklist {checklist_code} has no item {title!r}")
    current = str(item["status"])
    if target == current:
        raise StateError(f"checklist item {title!r} is already {target}")
    if target not in _ITEM_TRANSITIONS[current]:
        raise StateError(f"checklist item {title!r} cannot move from {current} to {target}")
    completed_by, completed_on, cleaned_evidence = "", "", ""
    if target == "waived" and int(item["required"]):
        raise ConflictError(f"required item {title!r} cannot be waived; it must be done")
    if target == "done":
        if not on.strip():
            raise ValidationError("completing an item needs its completion date")
        day = v.parse_date(on, "completion date")
        deadline = v.parse_date(str(checklist["deadline_on"]), "checklist deadline")
        if day > deadline:
            raise ConflictError(f"completion date {day} is after the deadline {deadline}")
        cleaned_evidence = v.require_text(evidence, "evidence", 500)
        if item["kind"] == "library" and item["block_version_id"]:
            version = db.query_one(
                "SELECT code FROM biddesk_block_versions WHERE id = ?",
                (item["block_version_id"],),
            )
            if version:
                require_usable_version(
                    db, str(version["code"]), day, str(checklist["opportunity_sector"])
                )
        completed_by, completed_on = actor, day.isoformat()
    db.execute(
        "UPDATE biddesk_checklist_items SET status = ?, completed_by = ?,"
        " completed_on = ?, evidence = ? WHERE id = ?",
        (target, completed_by, completed_on, cleaned_evidence, item["id"]),
    )
    audit_row(
        db,
        actor,
        "biddesk_checklist.item_status",
        "biddesk_checklist",
        int(checklist["id"]),
        {"code": checklist_code, "title": title, "from": current, "to": target},
    )
    return checklist_detail(db, checklist_code)
