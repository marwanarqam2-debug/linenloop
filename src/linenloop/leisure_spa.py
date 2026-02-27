"""Spa and wellness treatment linen.

A treatment is a recipe: so many towels, robes and sheets per
session, a duration and a linen fee, offered at a venue that
actually runs treatments (a spa, leisure centre or gym -- not a
stadium bowl). Recording a day's sessions multiplies the recipe
exactly, so linen usage and its charge reconcile to the diary
without anyone estimating from the laundry bag.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    ratio_bps,
    require_cents,
    require_count,
    stamp,
)
from linenloop.leisure_venues import require_active_venue
from linenloop.records import create_coded, fetch_coded_row, list_select

TREATMENT_VENUE_KINDS = ("spa", "leisure_centre", "gym")
TREATMENT_STATUSES = ("active", "retired")

_SELECT = (
    "SELECT x.*, vn.code AS venue_code FROM leisure_spa_treatments x"
    " JOIN leisure_venues vn ON vn.id = x.venue_id"
)
_SESSION_SELECT = (
    "SELECT x.*, t.code AS treatment_code, vn.code AS venue_code"
    " FROM leisure_spa_sessions x"
    " JOIN leisure_spa_treatments t ON t.id = x.treatment_id"
    " JOIN leisure_venues vn ON vn.id = t.venue_id"
)


@mutation
def add_treatment(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    name: str,
    duration_minutes: int = 60,
    price_cents: int = 0,
    linen_fee_cents: int = 0,
    towels_per_session: int = 0,
    robes_per_session: int = 0,
    sheets_per_session: int = 0,
) -> Row:
    code = v.require_code(code, "treatment code")
    venue = require_active_venue(db, venue_code)
    if venue["venue_kind"] not in TREATMENT_VENUE_KINDS:
        raise ValidationError(
            f"venue {venue_code} is a {venue['venue_kind']};"
            " treatments run at a spa, leisure centre or gym"
        )
    treatment_name = v.require_text(name, "treatment name")
    clash = db.query_one(
        "SELECT code FROM leisure_spa_treatments WHERE venue_id = ? AND LOWER(name) = LOWER(?)",
        (venue["id"], treatment_name),
    )
    if clash:
        raise ConflictError(f"venue {venue_code} already offers {treatment_name} ({clash['code']})")
    pieces = {
        "towels_per_session": require_count(towels_per_session, "towels per session", 0, 100),
        "robes_per_session": require_count(robes_per_session, "robes per session", 0, 100),
        "sheets_per_session": require_count(sheets_per_session, "sheets per session", 0, 100),
    }
    if not any(pieces.values()):
        raise ValidationError("a treatment recipe must use at least one piece of linen")
    create_coded(
        db,
        actor,
        "leisure_spa_treatments",
        "leisure_spa_treatment",
        "spa treatment",
        {
            "code": code,
            "venue_id": int(venue["id"]),
            "name": treatment_name,
            "duration_minutes": require_count(duration_minutes, "duration minutes", 1, 1440),
            "price_cents": require_cents(price_cents, "treatment price cents"),
            "linen_fee_cents": require_cents(linen_fee_cents, "linen fee cents"),
            **pieces,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_treatment(db, code)


def get_treatment(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _SELECT, code, "spa treatment")
    row["pieces_per_session"] = (
        int(row["towels_per_session"])
        + int(row["robes_per_session"])
        + int(row["sheets_per_session"])
    )
    row["linen_share_bps"] = ratio_bps(int(row["linen_fee_cents"]), int(row["price_cents"]))
    return row


def list_treatments(db: Database, venue_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_select(db, _SELECT, "x.code", limit, ("vn.code", venue_code or None))


@mutation
def add_sessions(
    db: Database,
    actor: str,
    code: str,
    treatment_code: str,
    session_on: str,
    session_count: int,
) -> Row:
    """Record a day's sessions; usage is the recipe times the diary."""
    code = v.require_code(code, "spa session code")
    day = v.parse_date(session_on, "session date")
    count = require_count(session_count, "session count", 1)
    treatment = get_treatment(db, treatment_code)
    if treatment["status"] != "active":
        raise StateError(f"treatment {treatment_code} is {treatment['status']}")
    create_coded(
        db,
        actor,
        "leisure_spa_sessions",
        "leisure_spa_session",
        "spa session record",
        {
            "code": code,
            "treatment_id": int(treatment["id"]),
            "session_on": day.isoformat(),
            "session_count": count,
            "towels_used": count * int(treatment["towels_per_session"]),
            "robes_used": count * int(treatment["robes_per_session"]),
            "sheets_used": count * int(treatment["sheets_per_session"]),
            "linen_charge_cents": count * int(treatment["linen_fee_cents"]),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return fetch_coded_row(db, _SESSION_SELECT, code, "spa session record")


def spa_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Linen usage and charge per venue and treatment in a period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT vn.code AS venue_code, t.code AS treatment_code,"
        " COALESCE(SUM(x.session_count), 0) AS sessions,"
        " COALESCE(SUM(x.towels_used), 0) AS towels_used,"
        " COALESCE(SUM(x.robes_used), 0) AS robes_used,"
        " COALESCE(SUM(x.sheets_used), 0) AS sheets_used,"
        " COALESCE(SUM(x.linen_charge_cents), 0) AS linen_charge_cents"
        " FROM leisure_spa_sessions x"
        " JOIN leisure_spa_treatments t ON t.id = x.treatment_id"
        " JOIN leisure_venues vn ON vn.id = t.venue_id"
        " WHERE x.status = 'recorded' AND x.session_on BETWEEN ? AND ?"
        " GROUP BY vn.code, t.code ORDER BY vn.code, t.code",
        (start.isoformat(), end.isoformat()),
    )
    for row in rows:
        row["pieces_used"] = (
            int(row["towels_used"]) + int(row["robes_used"]) + int(row["sheets_used"])
        )
    return rows
