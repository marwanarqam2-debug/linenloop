"""Hygiene audits: scored checklists, corrective actions, re-audits.

An audit is a checklist scored item by item against a stated pass
threshold. Two rules keep the score honest: every item must be
scored before completion (an unscored item is unknown, not a pass),
and a failed critical item fails the audit outright however good
the arithmetic looks. Corrective actions hang off the audit with
owners and due dates; a conditional or failed audit can schedule a
re-audit that copies the checklist, so the re-check measures the
same thing the first audit measured. This is site hygiene, distinct
from plant quality inspections of washed pieces.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.foodbev_common import (
    AUDIT_SELECT,
    active_site,
    fetch_audit,
    fetch_programme,
    ratio_bps,
    require_bps,
    require_count,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    list_by_status,
    list_child_rows,
    record_status_change,
)

AUDIT_STATUSES = ("scheduled", "in_progress", "completed", "cancelled")
ITEM_CATEGORIES = ("storage", "handling", "separation", "temperature", "cleaning", "records")
ACTION_STATUSES = ("open", "done", "verified")
SEVERITIES = ("minor", "major", "critical")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}


def audit_items(db: Database, audit_id: int) -> list[Row]:
    return list_child_rows(db, "hygiene_audit_items", "audit_id", audit_id, 1000)


def audit_actions(db: Database, audit_id: int) -> list[Row]:
    return list_child_rows(db, "hygiene_actions", "audit_id", audit_id, 1000)


def _score(items: list[Row]) -> tuple[int, int, int | None, bool]:
    scored = [i for i in items if i["score_points"] is not None]
    earned = sum(int(i["score_points"]) for i in scored)
    possible = sum(int(i["max_points"]) for i in items)
    critical_failed = any(
        i["critical"] and i["score_points"] is not None and int(i["score_points"]) == 0
        for i in items
    )
    bps = ratio_bps(earned, possible) if possible and len(scored) == len(items) else None
    return earned, possible, bps, critical_failed


def _decorate(db: Database, row: Row) -> Row:
    items = audit_items(db, int(row["id"]))
    earned, possible, bps, critical_failed = _score(items)
    row["items"] = items
    row["actions"] = audit_actions(db, int(row["id"]))
    row["earned_points"] = earned
    row["possible_points"] = possible
    row["score_bps"] = bps
    row["critical_failed"] = critical_failed
    row["open_actions"] = sum(1 for a in row["actions"] if a["status"] == "open")
    return row


@mutation
def add_audit(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    auditor: str,
    scheduled_on: str,
    pass_threshold_bps: int,
    programme_code: str | None = None,
) -> Row:
    code = v.require_code(code)
    site = active_site(db, customer_code, site_code)
    threshold = require_bps(pass_threshold_bps, "pass threshold basis points")
    if threshold == 0:
        raise ValidationError("pass threshold must be positive; everything passing is no audit")
    day = v.parse_date(scheduled_on, "scheduled date")
    programme_id: int | None = None
    if programme_code:
        programme = fetch_programme(db, programme_code)
        if int(programme["site_id"]) != int(site["id"]):
            raise StateError(f"programme {programme_code} serves site {programme['site_code']}")
        programme_id = int(programme["id"])
    ensure_new_code(db, "hygiene_audits", code, "hygiene audit")
    cursor = db.execute(
        "INSERT INTO hygiene_audits (code, customer_id, site_id, programme_id, auditor,"
        " scheduled_on, pass_threshold_bps, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            site["customer_id"],
            site["id"],
            programme_id,
            v.require_text(auditor, "auditor", 100),
            day.isoformat(),
            threshold,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor, "hygiene_audit.add", "hygiene_audit", int(cursor.lastrowid or 0), {"code": code}
    )
    return get_audit(db, code)


def get_audit(db: Database, code: str) -> Row:
    return _decorate(db, fetch_audit(db, code))


def list_audits(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    rows = list_by_status(db, AUDIT_SELECT, "a", AUDIT_STATUSES, status, limit)
    return [_decorate(db, row) for row in rows]


@mutation
def add_audit_item(
    db: Database,
    actor: str,
    code: str,
    category: str,
    label: str,
    max_points: int,
    critical: bool = False,
) -> Row:
    """Add a checklist item while the audit is still scheduled:
    changing the checklist mid-audit moves the goalposts."""
    points = require_count(max_points, "max points", 1, 1000)
    row = fetch_audit(db, code)
    if row["status"] != "scheduled":
        raise StateError(f"hygiene audit {code} is {row['status']}; checklist is frozen")
    label = v.require_text(label, "label", 200)
    duplicate = db.query_one(
        "SELECT id FROM hygiene_audit_items WHERE audit_id = ? AND label = ?",
        (row["id"], label),
    )
    if duplicate:
        raise ConflictError(f"hygiene audit {code} already checks {label!r}")
    cursor = db.execute(
        "INSERT INTO hygiene_audit_items (audit_id, category, label, max_points, critical)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            row["id"],
            v.require_choice(category, ITEM_CATEGORIES, "item category"),
            label,
            points,
            1 if critical else 0,
        ),
    )
    db.audit(
        actor,
        "hygiene_audit.item",
        "hygiene_audit",
        int(row["id"]),
        {"code": code, "label": label, "item_id": int(cursor.lastrowid or 0)},
    )
    return get_audit(db, code)


@mutation
def start_audit(db: Database, actor: str, code: str, started_on: str) -> Row:
    day = v.parse_date(started_on, "started date")
    row = fetch_audit(db, code)
    check_transition(str(row["status"]), "in_progress", _TRANSITIONS, "hygiene audit", code)
    if not audit_items(db, int(row["id"])):
        raise ConflictError(f"hygiene audit {code} has no checklist items")
    db.execute(
        "UPDATE hygiene_audits SET started_on = ? WHERE id = ?", (day.isoformat(), row["id"])
    )
    record_status_change(db, actor, "hygiene_audits", "hygiene_audit", code, row, "in_progress")
    return get_audit(db, code)


@mutation
def score_item(
    db: Database, actor: str, code: str, item_id: int, score_points: int, evidence: str = ""
) -> Row:
    """Score one item. A deduction without evidence is an opinion;
    evidence is required whenever points are lost."""
    score = require_count(score_points, "score points", 0, 1000)
    row = fetch_audit(db, code)
    if row["status"] != "in_progress":
        raise StateError(f"hygiene audit {code} is {row['status']}; start it before scoring")
    item = db.query_one(
        "SELECT * FROM hygiene_audit_items WHERE id = ? AND audit_id = ?", (item_id, row["id"])
    )
    if item is None:
        raise ConflictError(f"hygiene audit {code} has no checklist item {item_id}")
    if score > int(item["max_points"]):
        raise ValidationError(
            f"score {score} exceeds the item maximum {item['max_points']};"
            " bonus points are not a hygiene control"
        )
    note = v.optional_text(evidence, "evidence", 500)
    if score < int(item["max_points"]) and not note:
        raise ValidationError("evidence is required when points are deducted")
    db.execute(
        "UPDATE hygiene_audit_items SET score_points = ?, evidence = ? WHERE id = ?",
        (score, note, item_id),
    )
    db.audit(
        actor,
        "hygiene_audit.score",
        "hygiene_audit",
        int(row["id"]),
        {"code": code, "item_id": item_id, "score_points": score},
    )
    return get_audit(db, code)


@mutation
def complete_audit(db: Database, actor: str, code: str, completed_on: str) -> Row:
    day = v.parse_date(completed_on, "completed date")
    row = fetch_audit(db, code)
    check_transition(str(row["status"]), "completed", _TRANSITIONS, "hygiene audit", code)
    items = audit_items(db, int(row["id"]))
    unscored = [i for i in items if i["score_points"] is None]
    if unscored:
        raise ConflictError(
            f"hygiene audit {code} has {len(unscored)} unscored item(s); unknown is not a pass"
        )
    if row["started_on"] and day < v.parse_date(str(row["started_on"]), "started date"):
        raise ValidationError("completed date must not be before the started date")
    _, _, bps, critical_failed = _score(items)
    if bps is None:  # unscored items were refused above
        raise ConflictError(f"hygiene audit {code} cannot be scored yet")
    threshold = int(row["pass_threshold_bps"])
    if critical_failed or bps < threshold - 1000:
        outcome = "fail"
    elif bps < threshold:
        outcome = "conditional"
    else:
        outcome = "pass"
    db.execute(
        "UPDATE hygiene_audits SET completed_on = ?, outcome = ?, score_bps = ? WHERE id = ?",
        (day.isoformat(), outcome, bps, row["id"]),
    )
    record_status_change(
        db,
        actor,
        "hygiene_audits",
        "hygiene_audit",
        code,
        row,
        "completed",
        detail={"code": code, "outcome": outcome, "score_bps": bps},
    )
    return get_audit(db, code)


@mutation
def cancel_audit(db: Database, actor: str, code: str, reason: str) -> Row:
    row = fetch_audit(db, code)
    check_transition(str(row["status"]), "cancelled", _TRANSITIONS, "hygiene audit", code)
    record_status_change(
        db,
        actor,
        "hygiene_audits",
        "hygiene_audit",
        code,
        row,
        "cancelled",
        detail={"code": code, "reason": v.require_text(reason, "reason")},
    )
    return get_audit(db, code)
