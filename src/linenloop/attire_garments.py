"""The garment catalogue: one row per physical hire piece.

A garment is not a product line; it is the actual dress, suit or
costume on the rail, with its size, colour, condition grade, daily
rental value, replacement value, deposit share and cleaning buffer.
Two identical dresses are two rows, because only one of them can be
out on Saturday. Condition ``poor`` takes a piece off the hire rail
without retiring it -- it may be repairable -- while ``retired`` is
the end of the line and refuses while open bookings still promise
the piece. Status moves are guarded here; dispatch, return and
cleaning move pieces between ``available``, ``hired`` and
``cleaning`` as side effects of those acts, never by hand, so the
rail state always has a cause an operator can point at.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.attire_common import (
    MAX_BUFFER_DAYS,
    category,
    condition,
    require_bps,
    require_cents,
    require_count,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp

GARMENT_STATUSES = ("available", "hired", "cleaning", "repair", "retired")
# Hand moves only: hired/cleaning are entered by dispatch/return.
_MANUAL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "available": ("repair", "retired"),
    "hired": (),
    "cleaning": (),
    "repair": ("available", "retired"),
    "retired": ("repair",),
}
_SELECT = "SELECT x.* FROM attire_garments x"


@mutation
def add_garment(
    db: Database,
    actor: str,
    code: str,
    name: str,
    category_name: str,
    size_label: str,
    daily_rate_cents: int,
    replacement_cents: int,
    acquired_on: str,
    *,
    colour: str = "",
    condition_grade: str = "excellent",
    deposit_bps: int = 5000,
    cleaning_buffer_days: int = 1,
) -> Row:
    """Catalogue one hire piece with its rental and deposit terms."""
    code = v.require_code(code, "garment code")
    acquired = v.parse_date(acquired_on, "acquired on")
    rate = require_cents(daily_rate_cents, "daily rate", 1)
    replacement = require_cents(replacement_cents, "replacement value", 1)
    if rate > replacement:
        # A day's hire dearer than the garment itself is a data
        # error, not a pricing strategy; refuse it at the door.
        raise ConflictError("daily rate must not exceed replacement value")
    create_coded(
        db,
        actor,
        "attire_garments",
        "attire_garment",
        "garment",
        {
            "code": code,
            "name": v.require_text(name, "garment name"),
            "category": category(category_name),
            "size_label": v.require_text(size_label, "size label", 20),
            "colour": v.optional_text(colour, "colour", 40),
            "condition_grade": condition(condition_grade),
            "daily_rate_cents": rate,
            "replacement_cents": replacement,
            "deposit_bps": require_bps(deposit_bps, "deposit basis points"),
            "cleaning_buffer_days": require_count(
                cleaning_buffer_days, "cleaning buffer days", 0, MAX_BUFFER_DAYS
            ),
            "acquired_on": acquired.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_garment(db, code)


def get_garment(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "garment")


def list_garments(
    db: Database,
    status: str | None = None,
    category_name: str | None = None,
    size_label: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, GARMENT_STATUSES)
    cat = category(category_name) if category_name else None
    size = v.require_text(size_label, "size label", 20) if size_label else None
    return list_select(
        db,
        _SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.category", cat),
        ("x.size_label", size),
    )


def garment_detail(db: Database, code: str) -> Row:
    """One garment with hire history counts and open commitments."""
    garment = get_garment(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM attire_bookings b WHERE b.garment_id = ?"
        "   OR b.ensemble_id IN (SELECT ensemble_id FROM attire_ensemble_pieces"
        "        WHERE garment_id = ?)) AS hires,"
        " (SELECT COUNT(*) FROM attire_bookings b WHERE (b.garment_id = ?"
        "   OR b.ensemble_id IN (SELECT ensemble_id FROM attire_ensemble_pieces"
        "        WHERE garment_id = ?))"
        "   AND b.status IN ('reserved', 'confirmed', 'dispatched')) AS open_hires,"
        " (SELECT COUNT(*) FROM attire_damage d WHERE d.garment_id = ?"
        "   AND d.status = 'approved') AS damage_events,"
        " (SELECT COALESCE(SUM(net_cents), 0) FROM attire_bookings b"
        "   WHERE b.garment_id = ?"
        "   AND b.status IN ('dispatched', 'returned', 'settled')) AS revenue_cents",
        (garment["id"],) * 6,
    )
    if counts is None:  # aggregate without GROUP BY always returns a row
        raise StateError("aggregate query returned no row")
    garment.update({key: int(counts[key]) for key in counts})
    return garment


def open_booking_count(db: Database, garment_id: int) -> int:
    """Open hires promising this piece, directly or via an ensemble."""
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM attire_bookings b"
        " WHERE (b.garment_id = ? OR b.ensemble_id IN"
        "   (SELECT ensemble_id FROM attire_ensemble_pieces WHERE garment_id = ?))"
        " AND b.status IN ('reserved', 'confirmed', 'dispatched')",
        (garment_id, garment_id),
    )
    return int(row["n"]) if row else 0


@mutation
def set_garment_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Hand move: to repair, back to the rail, or retired.

    ``hired`` and ``cleaning`` are refused here even though they are
    real statuses: only dispatch and return may put a piece there,
    otherwise the rail and the booking ledger disagree. Retiring
    refuses while open bookings promise the piece, and returning a
    poor-condition piece to the rail refuses until its condition is
    honestly better -- repair completion is the operator asserting
    that, so the condition is lifted to ``fair`` with the move.
    """
    garment = get_garment(db, code)
    target = v.require_choice(status, GARMENT_STATUSES, "status")
    if target in ("hired", "cleaning"):
        raise StateError(f"garment {code} becomes {target} only through dispatch or return")
    if target == "retired" and open_booking_count(db, int(garment["id"])) > 0:
        raise StateError(f"garment {code} has open bookings; settle or cancel them first")
    extra: dict[str, object] = {}
    if target == "available" and garment["condition_grade"] == "poor":
        extra["condition_grade"] = "fair"
    move_status(
        db,
        actor,
        "attire_garments",
        "attire_garment",
        "garment",
        garment,
        target,
        _MANUAL_TRANSITIONS,
        extra=extra,
    )
    return get_garment(db, code)


def require_hireable(garment: Row) -> None:
    """Refuse a piece that cannot honestly be promised for hire."""
    if garment["status"] in ("retired", "repair"):
        raise ConflictError(f"garment {garment['code']} is {garment['status']}, not hireable")
    if garment["condition_grade"] == "poor":
        raise ConflictError(f"garment {garment['code']} is in poor condition; repair it first")
