"""Shared plumbing for the biddesk round (commercial IV).

Tenders already price a bid and civic lots already award one; this
round is the desk that decides whether to bid at all and learns
from the answer. A reusable answer library carries versioned,
second-person-approved blocks with review and expiry dates, so an
expired claim can never be approved into a submission. An
opportunity pipeline moves through guarded stages; a bid/no-bid
scorecard weights its criteria in basis points summing to exactly
10000 and scores them exactly before a second person signs the
decision. Competitor intelligence, submission checklists with
deadlines, and coded win/loss reviews -- price gaps in integer
cents and basis points, lessons feeding library updates -- close
the loop. Money is integer USD cents, ratios are basis points,
and every date a decision depends on is explicit.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div, round_fraction
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "CRITERIA",
    "OPEN_STAGES",
    "REASONS",
    "SECTORS",
    "STAGES",
    "VALUE_BANDS",
    "audit",
    "create_row",
    "fetch_coded",
    "insert_child_row",
    "list_rows",
    "move",
    "party_code",
    "price_gap",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_date_order",
    "require_second_person",
    "round_div",
    "sector",
    "stamp",
    "value_band",
    "weighted_score_bps",
    "word_count",
]

CHILD_TABLES = frozenset(
    {
        "biddesk_block_usage",
        "biddesk_scorecard_criteria",
        "biddesk_competitor_intel",
        "biddesk_checklist_items",
    }
)
MAX_CENTS = 10**12
SECTORS = ("healthcare", "hospitality", "education", "industrial", "public", "leisure")
STAGES = (
    "spotted",
    "qualifying",
    "scoring",
    "writing",
    "review",
    "submitted",
    "won",
    "lost",
    "no_bid",
    "withdrawn",
)
OPEN_STAGES = ("spotted", "qualifying", "scoring", "writing", "review")
CRITERIA = (
    "strategic_fit",
    "capability",
    "capacity",
    "margin",
    "competition",
    "relationship",
    "delivery_risk",
    "compliance",
)
MANDATORY_CRITERIA = ("capability", "margin")
REASONS = (
    "price",
    "quality",
    "incumbency",
    "capacity",
    "compliance",
    "relationship",
    "timing",
    "scope",
    "other",
)
# (band, exclusive upper bound in cents); the last band is open-ended.
VALUE_BANDS: tuple[tuple[str, int | None], ...] = (
    ("small", 5_000_000),
    ("medium", 25_000_000),
    ("large", 100_000_000),
    ("major", None),
)

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def party_code(value: str, field: str) -> str:
    """A buyer/owner/incumbent reference as a coded string."""
    return v.require_code(value, field)


def sector(value: str, *, allow_all: bool = False) -> str:
    """One market sector; library blocks may also span ``all``."""
    choices = (*SECTORS, "all") if allow_all else SECTORS
    return v.require_choice(value, choices, "sector")


def value_band(estimated_value_cents: int) -> str:
    """The reporting band for an estimated contract value."""
    for band, ceiling in VALUE_BANDS:
        if ceiling is None or estimated_value_cents < ceiling:
            return band
    raise AssertionError("unreachable: last band is open-ended")


def word_count(body: str) -> int:
    """Words in an answer block, counted on whitespace exactly."""
    return len(body.split())


def weighted_score_bps(criteria: list[Row]) -> int:
    """Exact weighted score: sum(weight x score) / 10000, half-up once.

    Weights and scores are both basis points, so the numerator is
    exact integer arithmetic held as a Fraction until the single
    presentation rounding; no float ever touches a bid decision.
    """
    total = sum(
        (Fraction(int(row["weight_bps"]) * int(row["score_bps"]), BPS_WHOLE) for row in criteria),
        Fraction(0),
    )
    return round_fraction(total)


def price_gap(our_cents: int, winning_cents: int) -> tuple[int, int]:
    """(gap cents, gap bps of the winning price); signed, exact.

    Positive means we were dearer than the winner. A zero winning
    price (a free or undisclosed award) reads as zero bps rather
    than dividing by nothing; the cents gap still tells the story.
    """
    gap = our_cents - winning_cents
    return gap, ratio_bps(gap, winning_cents) if winning_cents > 0 else 0


def require_date_order(earlier: date, later: date, earlier_field: str, later_field: str) -> None:
    """Refuse a reversed date pair, naming both fields."""
    if later < earlier:
        raise ValidationError(f"{later_field} must not be before {earlier_field}")


def require_fresh(expires_on: str, on: date, what: str) -> None:
    """Refuse expired library material for a dated act.

    Expiry is exclusive of the act date: a block expiring on the
    submission day is already stale for that submission, because
    the buyer reads it after the deadline, not before.
    """
    if date.fromisoformat(expires_on) <= on:
        raise ConflictError(f"{what} expired on {expires_on}; it cannot be used on {on}")


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_coded_row(db, select, code, label)


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    return create_coded(db, actor, table, entity, label, values, detail)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


insert_child_row = child_inserter(CHILD_TABLES)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, Any],
) -> None:
    audit_row(db, actor, action, entity, row_id, detail)


def move(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    status: str,
    transitions: dict[str, tuple[str, ...]],
    extra: Mapping[str, object] | None = None,
) -> None:
    """Validate and apply one status move, audited (shared shape)."""
    move_status(db, actor, table, entity, label, row, status, transitions, extra=extra)
