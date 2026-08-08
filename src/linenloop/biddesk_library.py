"""Library versions and usage: approval, expiry, provenance.

Each version of a block carries its own words, author, review date
and expiry date. Drafting the next version never disturbs the
approved one a live bid is using. Approval is a second-person act
-- the author never approves their own claims -- and it supersedes
the previously approved version in the same transaction, stamping
the block with the new current version and its dates. A version
whose expiry has already passed cannot be approved at all, and an
approved version past expiry cannot be recorded as used in a
submission: that pair of refusals is what keeps stale certificates,
headcounts and capacity claims out of tenders. Usage rows are the
provenance trail, one per version, opportunity and section, so
"which words did we send that buyer?" always has an answer.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.biddesk_blocks import get_block
from linenloop.biddesk_common import (
    insert_child_row,
    require_date_order,
    require_fresh,
    word_count,
)
from linenloop.biddesk_opportunities import get_opportunity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)

VERSION_STATUSES = ("draft", "approved", "superseded", "rejected")
_VERSION_SELECT = (
    "SELECT x.*, b.code AS block_code, b.title AS block_title,"
    " b.sector AS block_sector, b.status AS block_status"
    " FROM biddesk_block_versions x JOIN biddesk_blocks b ON b.id = x.block_id"
)
_USAGE_SELECT = (
    "SELECT u.*, ver.code AS version_code, ver.version_no, b.code AS block_code,"
    " o.code AS opportunity_code FROM biddesk_block_usage u"
    " JOIN biddesk_block_versions ver ON ver.id = u.version_id"
    " JOIN biddesk_blocks b ON b.id = ver.block_id"
    " JOIN biddesk_opportunities o ON o.id = u.opportunity_id"
)


@mutation
def add_version(
    db: Database,
    actor: str,
    code: str,
    block_code: str,
    body: str,
    review_on: str,
    expires_on: str,
) -> Row:
    """Draft the next version of a block; numbering is automatic."""
    code = v.require_code(code, "version code")
    block = get_block(db, block_code)
    if block["status"] == "retired":
        raise StateError(f"library block {block_code} is retired; reinstate it first")
    text = v.require_text(body, "answer body", 20000)
    review = v.parse_date(review_on, "review date")
    expires = v.parse_date(expires_on, "expiry date")
    require_date_order(review, expires, "review date", "expiry date")
    if review == expires:
        raise ValidationError("review date must be before expiry date")
    top = db.query_one(
        "SELECT COALESCE(MAX(version_no), 0) AS n FROM biddesk_block_versions WHERE block_id = ?",
        (block["id"],),
    )
    create_coded(
        db,
        actor,
        "biddesk_block_versions",
        "biddesk_block_version",
        "block version",
        {
            "code": code,
            "block_id": block["id"],
            "version_no": int(top["n"]) + 1 if top else 1,
            "body": text,
            "word_count": word_count(text),
            "author": actor,
            "review_on": review.isoformat(),
            "expires_on": expires.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "block": block_code},
    )
    return get_version(db, code)


def get_version(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _VERSION_SELECT, code, "block version")


def list_versions(
    db: Database, block_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, VERSION_STATUSES)
    block = v.require_code(block_code, "block code") if block_code else None
    if block is None:
        return list_select(
            db, _VERSION_SELECT, "b.code, x.version_no", limit, ("x.status", cleaned)
        )
    return db.query(
        _VERSION_SELECT + " WHERE b.code = ? AND (? IS NULL OR x.status = ?)"
        " ORDER BY x.version_no LIMIT ?",
        (block, cleaned, cleaned, limit),
    )


@mutation
def approve_version(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve a draft version (second person, unexpired), superseding."""
    version = get_version(db, code)
    day = v.parse_date(on, "approval date")
    if version["status"] != "draft":
        raise StateError(f"block version {code} is {version['status']}, not draft")
    if version["block_status"] == "retired":
        raise StateError(f"library block {version['block_code']} is retired")
    require_second_person(actor, str(version["author"]), f"approving block version {code}")
    require_fresh(str(version["expires_on"]), day, f"block version {code}")
    db.execute(
        "UPDATE biddesk_block_versions SET status = 'superseded'"
        " WHERE block_id = ? AND status = 'approved'",
        (version["block_id"],),
    )
    db.execute(
        "UPDATE biddesk_block_versions SET status = 'approved', approved_by = ?,"
        " approved_on = ? WHERE id = ?",
        (actor, day.isoformat(), version["id"]),
    )
    db.execute(
        "UPDATE biddesk_blocks SET status = 'approved', current_version = ?,"
        " review_on = ?, expires_on = ?, approved_by = ?, approved_on = ?"
        " WHERE id = ?",
        (
            version["version_no"],
            version["review_on"],
            version["expires_on"],
            actor,
            day.isoformat(),
            version["block_id"],
        ),
    )
    audit_row(
        db,
        actor,
        "biddesk_block_version.approve",
        "biddesk_block_version",
        int(version["id"]),
        {"code": code, "block": version["block_code"], "on": day.isoformat()},
    )
    return get_version(db, code)


@mutation
def reject_version(db: Database, actor: str, code: str, reason: str) -> Row:
    """Reject a draft version (second person, reason recorded)."""
    version = get_version(db, code)
    if version["status"] != "draft":
        raise StateError(f"block version {code} is {version['status']}, not draft")
    require_second_person(actor, str(version["author"]), f"rejecting block version {code}")
    db.execute(
        "UPDATE biddesk_block_versions SET status = 'rejected' WHERE id = ?",
        (version["id"],),
    )
    audit_row(
        db,
        actor,
        "biddesk_block_version.reject",
        "biddesk_block_version",
        int(version["id"]),
        {"code": code, "reason": v.require_text(reason, "rejection reason")},
    )
    return get_version(db, code)


def require_usable_version(db: Database, code: str, on: object, sector_name: str = "") -> Row:
    """An approved, unexpired version fit for a dated submission."""
    version = get_version(db, code)
    day = on if isinstance(on, date) else v.parse_date(str(on), "use date")
    if version["status"] != "approved":
        raise ConflictError(
            f"block version {code} is {version['status']}; only approved text ships"
        )
    if version["block_status"] != "approved":
        raise ConflictError(f"library block {version['block_code']} is not approved")
    require_fresh(str(version["expires_on"]), day, f"block version {code}")
    if sector_name and str(version["block_sector"]) not in ("all", sector_name):
        raise ConflictError(
            f"library block {version['block_code']} is scoped to"
            f" {version['block_sector']}, not {sector_name}"
        )
    return version


@mutation
def record_usage(
    db: Database, actor: str, version_code: str, opportunity_code: str, section: str, on: str
) -> Row:
    """Record approved text going into one opportunity's section."""
    day = v.parse_date(on, "use date")
    opportunity = get_opportunity(db, opportunity_code)
    if opportunity["status"] not in ("writing", "review", "submitted"):
        raise StateError(
            f"opportunity {opportunity_code} is {opportunity['status']};"
            " library text is used while writing, reviewing or submitting"
        )
    version = require_usable_version(db, version_code, day, str(opportunity["sector"]))
    cleaned_section = v.require_text(section, "section", 120)
    existing = db.query_one(
        "SELECT id FROM biddesk_block_usage WHERE version_id = ?"
        " AND opportunity_id = ? AND section = ?",
        (version["id"], opportunity["id"], cleaned_section),
    )
    if existing:
        raise ConflictError(
            f"block version {version_code} already used in {opportunity_code}"
            f" section {cleaned_section!r}"
        )
    row_id = insert_child_row(
        db,
        "biddesk_block_usage",
        {
            "version_id": version["id"],
            "opportunity_id": opportunity["id"],
            "section": cleaned_section,
            "used_on": day.isoformat(),
            "used_by": actor,
        },
    )
    audit_row(
        db,
        actor,
        "biddesk_block_usage.record",
        "biddesk_block_usage",
        row_id,
        {"version": version_code, "opportunity": opportunity_code, "section": cleaned_section},
    )
    row = db.query_one(_USAGE_SELECT + " WHERE u.id = ?", (row_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("usage row vanished after insert")
    return row


def list_usage(
    db: Database,
    block_code: str | None = None,
    opportunity_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    block = v.require_code(block_code, "block code") if block_code else None
    opportunity = v.require_code(opportunity_code, "opportunity code") if opportunity_code else None
    return db.query(
        _USAGE_SELECT + " WHERE (? IS NULL OR b.code = ?) AND (? IS NULL OR o.code = ?)"
        " ORDER BY u.used_on, u.id LIMIT ?",
        (block, block, opportunity, opportunity, limit),
    )
