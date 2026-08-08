"""Tender library blocks: the reusable answers, governed.

A block is one reusable answer -- capability, quality, compliance,
sustainability, pricing method, service model, staffing, transition
-- owned by a named team and scoped to a sector or all of them.
The block row is the catalogue entry; the words live in versions
(:mod:`linenloop.biddesk_library`), so approving new text never
rewrites what a past submission actually said. A block reads
``draft`` until a version is approved, ``approved`` while its
current version is the live answer, and ``retired`` when the desk
stops offering it; retiring refuses while an open checklist still
points at one of its versions, because that submission is relying
on the words. Expiry is a date, not a status: the expiring report
surfaces blocks whose review or expiry falls inside a window,
already-expired ones included, because hiding the most overdue
answer is how stale claims reach buyers.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.biddesk_common import (
    party_code,
    sector,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

CATEGORIES = (
    "capability",
    "quality",
    "compliance",
    "sustainability",
    "pricing",
    "service",
    "staffing",
    "transition",
)
BLOCK_STATUSES = ("draft", "approved", "retired")
_BLOCK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("retired",),
    "approved": ("retired",),
    "retired": ("draft",),
}
_BLOCK_SELECT = "SELECT x.* FROM biddesk_blocks x"


@mutation
def add_block(
    db: Database,
    actor: str,
    code: str,
    title: str,
    category: str,
    owner: str,
    sector_name: str = "all",
) -> Row:
    code = v.require_code(code, "block code")
    create_coded(
        db,
        actor,
        "biddesk_blocks",
        "biddesk_block",
        "library block",
        {
            "code": code,
            "title": v.require_text(title, "block title"),
            "category": v.require_choice(category, CATEGORIES, "category"),
            "sector": sector(sector_name, allow_all=True),
            "owner": party_code(owner, "owner code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_block(db, code)


def get_block(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _BLOCK_SELECT, code, "library block")


def list_blocks(
    db: Database,
    status: str | None = None,
    category: str | None = None,
    sector_name: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BLOCK_STATUSES)
    cat = v.require_choice(category, CATEGORIES, "category") if category else None
    sec = sector(sector_name, allow_all=True) if sector_name else None
    return list_select(
        db,
        _BLOCK_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.category", cat),
        ("x.sector", sec),
    )


def block_detail(db: Database, code: str) -> Row:
    """One block with its versions and lifetime usage count."""
    block = get_block(db, code)
    versions = db.query(
        "SELECT code, version_no, status, word_count, author, approved_by,"
        " approved_on, review_on, expires_on FROM biddesk_block_versions"
        " WHERE block_id = ? ORDER BY version_no",
        (block["id"],),
    )
    usage = db.query_one(
        "SELECT COUNT(*) AS n FROM biddesk_block_usage u"
        " JOIN biddesk_block_versions ver ON ver.id = u.version_id"
        " WHERE ver.block_id = ?",
        (block["id"],),
    )
    block["versions"] = versions
    block["usage_count"] = int(usage["n"]) if usage else 0
    return block


@mutation
def set_block_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Retire a block, or reinstate a retired one back to draft.

    Approval is never set here: only approving a version makes a
    block approved, so the catalogue cannot claim live words that
    no second person has read. Reinstatement lands in draft for
    the same reason -- the old approval does not resurrect.
    """
    block = get_block(db, code)
    target = v.require_choice(status, BLOCK_STATUSES, "status")
    if target == "approved":
        raise StateError(f"library block {code} becomes approved only by approving a version")
    if target == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM biddesk_checklist_items i"
            " JOIN biddesk_block_versions ver ON ver.id = i.block_version_id"
            " JOIN biddesk_checklists c ON c.id = i.checklist_id"
            " WHERE ver.block_id = ? AND c.status IN ('draft', 'in_progress', 'ready')",
            (block["id"],),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"library block {code} is on {live['n']} open checklist item(s);"
                " finish or repoint those submissions first"
            )
    move_status(
        db,
        actor,
        "biddesk_blocks",
        "biddesk_block",
        "library block",
        block,
        target,
        _BLOCK_TRANSITIONS,
    )
    return get_block(db, code)


def expiring_blocks(db: Database, as_of: str, within_days: int = 60) -> list[Row]:
    """Approved blocks whose review or expiry lands in the window.

    Already-expired blocks stay in with negative days left: they
    are the urgent ones. ``due_kind`` says which date bites first.
    """
    day = v.parse_date(as_of, "as of date")
    v.require_int(within_days, "within days", 0, 3650)
    horizon = (day + timedelta(days=within_days)).isoformat()
    rows = db.query(
        "SELECT code, title, category, sector, owner, current_version,"
        " review_on, expires_on FROM biddesk_blocks"
        " WHERE status = 'approved' AND (review_on <= ? OR expires_on <= ?)"
        " ORDER BY expires_on, code",
        (horizon, horizon),
    )
    result: list[Row] = []
    for row in rows:
        review_due = str(row["review_on"]) <= horizon
        row["due_kind"] = "expiry" if str(row["expires_on"]) <= str(row["review_on"]) else "review"
        if not review_due:
            row["due_kind"] = "expiry"
        due = str(row["expires_on"] if row["due_kind"] == "expiry" else row["review_on"])
        row["days_left"] = (date.fromisoformat(due) - day).days
        row["expired"] = str(row["expires_on"]) <= day.isoformat()
        result.append(row)
    return result
