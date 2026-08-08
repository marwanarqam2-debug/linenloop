"""Checklist approval and submission: the deadline acts.

Ready is a second-person approval over a complete checklist --
every required item done, nothing blocked, pricing and signature
present -- and submission is its own act before the deadline with
a portal reference. Submitting moves the opportunity, stamps the
submitted price the review must later reconcile against, and
records library usage for every library item in the same
transaction, re-checking each version's expiry on the day, so
provenance is written by the act itself. Sending a ready
checklist back clears its approval; a missed deadline is marked
failed, never deleted.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.biddesk_checklists import (
    CHECKLIST_STATUSES,
    checklist_detail,
    get_checklist,
    items_of,
)
from linenloop.biddesk_common import (
    insert_child_row,
    require_date_order,
)
from linenloop.biddesk_library import require_usable_version
from linenloop.biddesk_opportunities import get_opportunity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    require_second_person,
)


def _require_ready(checklist: Row, items: list[Row], code: str) -> None:
    if not items:
        raise StateError(f"checklist {code} has no items")
    kinds = {str(row["kind"]) for row in items if int(row["required"])}
    for needed in ("pricing", "signature"):
        if needed not in kinds:
            raise StateError(f"checklist {code} has no required {needed} item")
    blocked = [str(row["title"]) for row in items if row["status"] == "blocked"]
    if blocked:
        raise StateError(f"checklist {code} has blocked items: {', '.join(blocked)}")
    undone = [
        str(row["title"]) for row in items if int(row["required"]) and row["status"] != "done"
    ]
    if undone:
        raise StateError(f"checklist {code} required items not done: {', '.join(undone)}")
    open_optional = [
        str(row["title"])
        for row in items
        if not int(row["required"]) and row["status"] in ("pending", "blocked")
    ]
    if open_optional:
        raise StateError(f"checklist {code} optional items still open: {', '.join(open_optional)}")


@mutation
def move_checklist(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Start, approve-ready (second person), send back, or fail."""
    checklist = get_checklist(db, code)
    target = v.require_choice(status, CHECKLIST_STATUSES, "status")
    current = str(checklist["status"])
    allowed: dict[str, tuple[str, ...]] = {
        "draft": ("in_progress", "failed"),
        "in_progress": ("ready", "failed"),
        "ready": ("in_progress",),
        "submitted": (),
        "failed": (),
    }
    if target == "submitted":
        raise StateError(f"checklist {code} is submitted via checklist-submit, not directly")
    if target == current:
        raise StateError(f"checklist {code} is already {target}")
    if target not in allowed[current]:
        raise StateError(f"checklist {code} cannot move from {current} to {target}")
    extra: dict[str, object] = {}
    if target == "ready":
        if not on.strip():
            raise ValidationError("approving a checklist ready needs its date")
        day = v.parse_date(on, "approval date")
        deadline = v.parse_date(str(checklist["deadline_on"]), "checklist deadline")
        if day > deadline:
            raise ConflictError(f"approval date {day} is after the deadline {deadline}")
        require_second_person(actor, str(checklist["prepared_by"]), f"approving checklist {code}")
        _require_ready(checklist, items_of(db, int(checklist["id"])), code)
        extra = {"approved_by": actor, "approved_on": day.isoformat()}
    if target == "in_progress" and current == "ready":
        extra = {"approved_by": "", "approved_on": ""}
    if target == "failed":
        if not on.strip():
            raise ValidationError("failing a checklist needs the date it was missed")
        day = v.parse_date(on, "failure date")
        deadline = v.parse_date(str(checklist["deadline_on"]), "checklist deadline")
        require_date_order(deadline, day, "checklist deadline", "failure date")
        if day == deadline:
            raise ValidationError("a checklist fails only after its deadline passes")
    assignments = ", ".join(f"{column} = ?" for column in extra)
    sql = "UPDATE biddesk_checklists SET status = ?"
    if assignments:
        sql += f", {assignments}"
    db.execute(sql + " WHERE id = ?", (target, *extra.values(), checklist["id"]))
    audit_row(
        db,
        actor,
        "biddesk_checklist.status",
        "biddesk_checklist",
        int(checklist["id"]),
        {"code": code, "from": current, "to": target},
    )
    return checklist_detail(db, code)


@mutation
def submit_checklist(
    db: Database, actor: str, code: str, on: str, portal_ref: str, our_price_cents: int
) -> Row:
    """Submit a ready checklist before its deadline; record usage."""
    checklist = get_checklist(db, code)
    if checklist["status"] != "ready":
        raise StateError(f"checklist {code} is {checklist['status']}, not ready")
    day = v.parse_date(on, "submission date")
    deadline = v.parse_date(str(checklist["deadline_on"]), "checklist deadline")
    if day > deadline:
        raise ConflictError(f"submission date {day} is after the deadline {deadline}")
    price = v.require_int(our_price_cents, "our price cents", 1, 10**12)
    reference = v.require_text(portal_ref, "portal reference", 200)
    opportunity = get_opportunity(db, str(checklist["opportunity_code"]))
    if opportunity["status"] not in ("writing", "review"):
        raise StateError(
            f"opportunity {opportunity['code']} is {opportunity['status']};"
            " only a bid being written or reviewed can be submitted"
        )
    items = items_of(db, int(checklist["id"]))
    _require_ready(checklist, items, code)
    for item in items:
        if item["kind"] == "library" and item["version_code"]:
            require_usable_version(db, str(item["version_code"]), day, str(opportunity["sector"]))
    db.execute(
        "UPDATE biddesk_checklists SET status = 'submitted', submitted_on = ?,"
        " portal_ref = ? WHERE id = ?",
        (day.isoformat(), reference, checklist["id"]),
    )
    db.execute(
        "UPDATE biddesk_opportunities SET status = 'submitted', submitted_on = ?,"
        " our_price_cents = ? WHERE id = ?",
        (day.isoformat(), price, opportunity["id"]),
    )
    for item in items:
        if item["kind"] == "library" and item["block_version_id"]:
            existing = db.query_one(
                "SELECT id FROM biddesk_block_usage WHERE version_id = ?"
                " AND opportunity_id = ? AND section = ?",
                (item["block_version_id"], opportunity["id"], item["title"]),
            )
            if not existing:
                insert_child_row(
                    db,
                    "biddesk_block_usage",
                    {
                        "version_id": item["block_version_id"],
                        "opportunity_id": opportunity["id"],
                        "section": item["title"],
                        "used_on": day.isoformat(),
                        "used_by": actor,
                    },
                )
    audit_row(
        db,
        actor,
        "biddesk_checklist.submit",
        "biddesk_checklist",
        int(checklist["id"]),
        {"code": code, "on": day.isoformat(), "portal_ref": reference},
    )
    return checklist_detail(db, code)
