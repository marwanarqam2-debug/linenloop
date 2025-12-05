"""Seasonal labour accommodation linen, charged by bed-week.

Workers housed for the season sleep in a block: beds, linen sets
per bed, changes per week, a unit price per piece. Occupancy is
recorded week by week -- never more occupied beds than the block
has -- and each week's linen pieces and charge are derived, never
typed in: occupied beds times sets per bed times changes per
week, priced exactly. Block totals are the sum of its weeks, so
an invoice for the season reconciles to the weeks somebody
actually slept there. Weeks sit inside the block's term, one row
per week, and only an active block takes occupancy.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import (
    insert_child_row,
    require_cents,
    require_count,
    stamp,
)
from linenloop.agri_holdings import get_site, require_site_capacity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    require_active_row,
)

BLOCK_STATUSES = ("draft", "active", "closed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("closed",),
    "closed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, s.code AS site_code FROM agri_accommodation_blocks x"
    " JOIN agri_sites s ON s.id = x.site_id"
)


@mutation
def add_block(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    name: str,
    beds: int,
    unit_price_cents: int,
    starts_on: str,
    ends_on: str,
    sets_per_bed: int = 1,
    changes_per_week: int = 1,
) -> Row:
    code = v.require_code(code, "accommodation block code")
    start, end = v.parse_period(starts_on, ends_on)
    bed_count = require_count(beds, "beds", 1)
    site = get_site(db, site_code)
    require_active_row(site, "site", site_code)
    require_site_capacity(site, bed_count, "block beds")
    create_coded(
        db,
        actor,
        "agri_accommodation_blocks",
        "agri_accommodation_block",
        "accommodation block",
        {
            "code": code,
            "site_id": int(site["id"]),
            "name": v.require_text(name, "block name"),
            "beds": bed_count,
            "sets_per_bed": require_count(sets_per_bed, "sets per bed", 1, 10),
            "changes_per_week": require_count(changes_per_week, "changes per week", 1, 7),
            "unit_price_cents": require_cents(unit_price_cents, "unit price cents", 1),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_block(db, code)


def _block_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "accommodation block")


def block_weeks(db: Database, block_id: int, limit: int = 10000) -> list[Row]:
    return list_child_rows(db, "agri_accommodation_weeks", "block_id", block_id, limit)


def get_block(db: Database, code: str) -> Row:
    block = _block_row(db, code)
    block["weeks"] = block_weeks(db, int(block["id"]))
    return block


def list_blocks(
    db: Database,
    site_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BLOCK_STATUSES)
    return list_select(
        db,
        _SELECT,
        "s.code, x.code",
        limit,
        ("s.code", site_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_block_status(db: Database, actor: str, code: str, status: str) -> Row:
    block = _block_row(db, code)
    move_status(
        db,
        actor,
        "agri_accommodation_blocks",
        "agri_accommodation_block",
        "accommodation block",
        block,
        status,
        _TRANSITIONS,
    )
    return get_block(db, code)


@mutation
def record_week(
    db: Database, actor: str, block_code: str, week_start: str, occupied_beds: int
) -> Row:
    """Record one occupied week; pieces and charge are derived."""
    week = v.parse_date(week_start, "week start")
    occupied = require_count(occupied_beds, "occupied beds")
    block = _block_row(db, block_code)
    if block["status"] != "active":
        raise StateError(
            f"accommodation block {block_code} is {block['status']};"
            " occupancy needs an active block"
        )
    if occupied > int(block["beds"]):
        raise ValidationError(
            f"occupied beds {occupied} exceeds block {block_code} beds {block['beds']}"
        )
    if not str(block["starts_on"]) <= week.isoformat() <= str(block["ends_on"]):
        raise ValidationError(
            f"week {week} sits outside block {block_code} term"
            f" {block['starts_on']}..{block['ends_on']}"
        )
    duplicate = db.query_one(
        "SELECT id FROM agri_accommodation_weeks WHERE block_id = ? AND week_start = ?",
        (block["id"], week.isoformat()),
    )
    if duplicate:
        raise ConflictError(f"accommodation block {block_code} already records week {week}")
    pieces = occupied * int(block["sets_per_bed"]) * int(block["changes_per_week"])
    charge = pieces * int(block["unit_price_cents"])
    insert_child_row(
        db,
        "agri_accommodation_weeks",
        {
            "block_id": int(block["id"]),
            "week_start": week.isoformat(),
            "occupied_beds": occupied,
            "linen_pieces": pieces,
            "charge_cents": charge,
        },
    )
    db.execute(
        "UPDATE agri_accommodation_blocks SET occupied_bed_weeks = occupied_bed_weeks + ?,"
        " linen_pieces = linen_pieces + ?, charge_cents = charge_cents + ? WHERE id = ?",
        (occupied, pieces, charge, block["id"]),
    )
    audit_row(
        db,
        actor,
        "agri_accommodation_block.week_add",
        "agri_accommodation_block",
        int(block["id"]),
        {
            "code": block_code,
            "week_start": week.isoformat(),
            "occupied_beds": occupied,
            "charge_cents": charge,
        },
    )
    return get_block(db, block_code)
