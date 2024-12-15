"""Shared arithmetic and plumbing for events and leisure.

Money is integer USD cents everywhere; floats and bools are refused
at every boundary, exactly as in the finance rounds. Quantities are
whole pieces. The one rounding rule is the house rule (half away
from zero, once, at the final division) via
:mod:`linenloop.arithmetic`; quantities that must cover demand
round up via ``ceil_div`` so a package quote or a towel depth never
understates what the venue needs.

Event schedules are naive local datetimes (``YYYY-MM-DDTHH:MM``):
a festival starts when the site clock says it starts, and windows
are compared against that same clock. Overlap is half-open, so a
collection window starting the minute an event ends is legal and
a delivery ending the minute it starts is legal.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_amount, ceil_div, ratio_bps, round_div
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ValidationError
from linenloop.records import create_coded, fetch_by_code, insert_child, list_select

__all__ = [
    "BOOKING_STATUSES",
    "CHILD_TABLES",
    "COUNT_PHASES",
    "DEPOSIT_KINDS",
    "HOLD_KINDS",
    "LIVE_BOOKING_STATUSES",
    "TOWEL_VENUE_KINDS",
    "VENUE_KINDS",
    "VENUE_STATUSES",
    "WINDOW_KINDS",
    "WINDOW_STATUSES",
    "audit",
    "bps_amount",
    "ceil_div",
    "create_row",
    "get_row",
    "insert_child_row",
    "list_rows",
    "moment_text",
    "overlaps",
    "parse_kinds",
    "parse_moment",
    "ratio_bps",
    "require_cents",
    "require_count",
    "round_div",
    "stamp",
]

VENUE_KINDS = (
    "festival_site",
    "stadium",
    "arena",
    "gym",
    "spa",
    "leisure_centre",
    "racecourse",
    "exhibition_ground",
)
TOWEL_VENUE_KINDS = ("gym", "spa", "leisure_centre")
VENUE_STATUSES = ("active", "suspended", "closed")
HOLD_KINDS = ("maintenance", "exclusive_use", "site_closure")
BOOKING_STATUSES = (
    "draft",
    "confirmed",
    "delivered",
    "in_progress",
    "collected",
    "settled",
    "cancelled",
)
LIVE_BOOKING_STATUSES = ("confirmed", "delivered", "in_progress", "collected")
DEPOSIT_KINDS = ("hold", "release", "forfeit")
WINDOW_KINDS = ("delivery", "collection")
WINDOW_STATUSES = ("planned", "confirmed", "completed", "missed", "cancelled")
COUNT_PHASES = ("delivery", "mid_event", "collection")

CHILD_TABLES = frozenset(
    {
        "events_package_lines",
        "events_booking_lines",
        "events_deposit_movements",
        "events_count_lines",
        "events_membership_snapshots",
        "events_settlement_lines",
    }
)

MAX_CENTS = 10**15
MAX_COUNT = 10_000_000


def require_cents(value: int, field: str, minimum: int | None = None) -> int:
    """Integer USD cents; bools and floats are not money."""
    return v.require_cents_amount(value, field, minimum=minimum, ledger_bound=MAX_CENTS)


def require_count(value: int, field: str, minimum: int = 0) -> int:
    """A whole-piece count, strictly an int, within a sane bound."""
    return v.require_strict_int(value, field, minimum, MAX_COUNT, noun="whole number")


def parse_moment(value: str, field: str) -> datetime:
    """A naive local ``YYYY-MM-DDTHH:MM`` moment, refused loudly otherwise."""
    moment = v.parse_moment(value, field)
    if moment.tzinfo is not None:
        raise ValidationError(f"{field} must be a local time without offset: {value!r}")
    if moment.second or moment.microsecond:
        raise ValidationError(f"{field} must be to the minute (YYYY-MM-DDTHH:MM): {value!r}")
    return moment


def moment_text(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def require_span(starts_at: str, ends_at: str, label: str) -> tuple[datetime, datetime]:
    """A validated half-open span; empty or reversed spans fail loudly."""
    start = parse_moment(starts_at, f"{label} start")
    end = parse_moment(ends_at, f"{label} end")
    if end <= start:
        raise ValidationError(f"{label} end must be after its start: {starts_at}..{ends_at}")
    return start, end


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    """Half-open overlap: touching at an endpoint is not a collision."""
    return a_start < b_end and b_start < a_end


def parse_kinds(text: str, field: str = "venue kinds") -> tuple[str, ...]:
    """Parse an explicit venue-kind set; empty and unknown kinds refuse."""
    kinds: list[str] = []
    for part in text.split(","):
        kind = v.require_choice(part, VENUE_KINDS, field)
        if kind in kinds:
            raise ValidationError(f"{field} names {kind} twice")
        kinds.append(kind)
    if not kinds:
        raise ValidationError(f"{field} must name at least one venue kind")
    return tuple(kinds)


def kinds_text(kinds: Sequence[str]) -> str:
    return ",".join(kinds)


def add_hours(moment: datetime, hours: int) -> datetime:
    return moment + timedelta(hours=hours)


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    """Insert one coded events row with duplicate check and audit."""
    return create_coded(db, actor, table, entity, label, values, detail)


def insert_child_row(db: Database, table: str, values: dict[str, object]) -> int:
    return insert_child(db, table, values, CHILD_TABLES)


def get_row(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_by_code(db, f"{select} WHERE x.code = ?", code, label, f"{label} code")


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, Any],
) -> None:
    db.audit(actor, action, entity, row_id, dict(detail))


def stamp() -> str:
    return utc_now()


def bps_of(amount_cents: int, bps: int) -> int:
    """Basis-point share of cents, rounded once, half away from zero."""
    v.require_int(bps, "basis points", 0, BPS_WHOLE)
    return bps_amount(amount_cents, bps)
