"""Lessons learned: reviews that change something, tracked.

A lesson is the action a win/loss review demands -- update a
library block, write a new one, fix pricing, change the process,
train the team -- with an owner and a due date. The library kinds
are bound to the library itself: an update lesson names its block
at creation, and completing it demands the resulting version,
which must belong to that block, be approved, and have been
approved no earlier than the review, so last year's text cannot
be passed off as this loss's lesson. A new-block lesson completes
against a block whose first approved version postdates the review.
Other kinds complete with a date and an owner attestation in the
audit trail. Dropping a lesson is allowed and recorded; silently
forgetting one is not, which is why overdue open lessons surface
in the overview and make it not ready.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.biddesk_blocks import get_block
from linenloop.biddesk_common import (
    party_code,
    require_date_order,
)
from linenloop.biddesk_library import get_version
from linenloop.biddesk_reviews import get_review
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

ACTION_KINDS = ("update_block", "new_block", "pricing", "process", "training")
LESSON_STATUSES = ("open", "in_progress", "done", "dropped")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "done", "dropped"),
    "in_progress": ("done", "dropped"),
    "done": (),
    "dropped": (),
}
_LESSON_SELECT = (
    "SELECT x.*, r.code AS review_code, r.reviewed_on, b.code AS block_code,"
    " ver.code AS resulting_version_code FROM biddesk_lessons x"
    " JOIN biddesk_reviews r ON r.id = x.review_id"
    " LEFT JOIN biddesk_blocks b ON b.id = x.block_id"
    " LEFT JOIN biddesk_block_versions ver ON ver.id = x.resulting_version_id"
)


@mutation
def add_lesson(
    db: Database,
    actor: str,
    code: str,
    review_code: str,
    title: str,
    action_kind: str,
    owner: str,
    due_on: str,
    block_code: str = "",
) -> Row:
    code = v.require_code(code, "lesson code")
    review = get_review(db, review_code)
    kind = v.require_choice(action_kind, ACTION_KINDS, "action kind")
    due = v.parse_date(due_on, "due date")
    reviewed = v.parse_date(str(review["reviewed_on"]), "review date")
    require_date_order(reviewed, due, "review date", "due date")
    block_id: int | None = None
    if kind == "update_block":
        if not block_code.strip():
            raise ValidationError("an update_block lesson must name its block")
        block_id = int(get_block(db, block_code)["id"])
    elif block_code.strip():
        raise ValidationError("only update_block lessons name a block at creation")
    create_coded(
        db,
        actor,
        "biddesk_lessons",
        "biddesk_lesson",
        "lesson",
        {
            "code": code,
            "review_id": review["id"],
            "title": v.require_text(title, "lesson title"),
            "action_kind": kind,
            "block_id": block_id,
            "owner": party_code(owner, "owner code"),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "review": review_code, "action_kind": kind},
    )
    return get_lesson(db, code)


def get_lesson(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LESSON_SELECT, code, "lesson")


def list_lessons(
    db: Database,
    status: str | None = None,
    action_kind: str | None = None,
    owner: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LESSON_STATUSES)
    kind = v.require_choice(action_kind, ACTION_KINDS, "action kind") if action_kind else None
    own = party_code(owner, "owner code") if owner else None
    return list_select(
        db,
        _LESSON_SELECT,
        "x.due_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.action_kind", kind),
        ("x.owner", own),
    )


def _require_resulting_version(db: Database, lesson: Row, version_code: str, day: object) -> int:
    if not version_code.strip():
        raise ValidationError(
            f"completing a {lesson['action_kind']} lesson needs its resulting version"
        )
    version = get_version(db, version_code)
    if version["status"] != "approved":
        raise ConflictError(
            f"resulting version {version_code} is {version['status']}, not approved"
        )
    reviewed = str(lesson["reviewed_on"])
    if str(version["approved_on"]) < reviewed:
        raise ConflictError(
            f"resulting version {version_code} was approved"
            f" {version['approved_on']}, before the review {reviewed}"
        )
    if lesson["action_kind"] == "update_block" and int(version["block_id"]) != int(
        lesson["block_id"]
    ):
        raise ConflictError(
            f"resulting version {version_code} belongs to"
            f" {version['block_code']}, not {lesson['block_code']}"
        )
    if lesson["action_kind"] == "new_block" and int(version["version_no"]) != 1:
        raise ConflictError(
            f"a new_block lesson completes against version 1, not {version['version_no']}"
        )
    return int(version["id"])


@mutation
def move_lesson(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str = "",
    resulting_version_code: str = "",
) -> Row:
    """Start, complete (library kinds prove it), or drop a lesson."""
    lesson = get_lesson(db, code)
    target = v.require_choice(status, LESSON_STATUSES, "status")
    current = str(lesson["status"])
    if target == current:
        raise StateError(f"lesson {code} is already {target}")
    if target not in _TRANSITIONS[current]:
        raise StateError(f"lesson {code} cannot move from {current} to {target}")
    extra: dict[str, object] = {}
    if target == "done":
        if not on.strip():
            raise ValidationError("completing a lesson needs its completion date")
        day = v.parse_date(on, "completion date")
        reviewed = v.parse_date(str(lesson["reviewed_on"]), "review date")
        require_date_order(reviewed, day, "review date", "completion date")
        if lesson["action_kind"] in ("update_block", "new_block"):
            extra["resulting_version_id"] = _require_resulting_version(
                db, lesson, resulting_version_code, day
            )
        elif resulting_version_code.strip():
            raise ValidationError("only library lessons complete against a resulting version")
        extra["completed_by"] = actor
        extra["completed_on"] = day.isoformat()
    elif resulting_version_code.strip():
        raise ValidationError("a resulting version is named only when completing")
    assignments = "".join(f", {column} = ?" for column in extra)
    db.execute(
        f"UPDATE biddesk_lessons SET status = ?{assignments} WHERE id = ?",  # noqa: S608
        (target, *extra.values(), lesson["id"]),
    )
    audit_row(
        db,
        actor,
        "biddesk_lesson.status",
        "biddesk_lesson",
        int(lesson["id"]),
        {"code": code, "from": current, "to": target},
    )
    return get_lesson(db, code)


def overdue_lessons(db: Database, as_of: str) -> list[Row]:
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        _LESSON_SELECT + " WHERE x.status IN ('open', 'in_progress') AND x.due_on < ?"
        " ORDER BY x.due_on, x.code",
        (day.isoformat(),),
    )
    for row in rows:
        from datetime import date

        row["days_overdue"] = (day - date.fromisoformat(str(row["due_on"]))).days
    return rows
