"""Shared arithmetic and plumbing for the maritime & transport vertical.

Counts are exact integers -- pieces, sets, berths, blankets -- and
money is exact integer USD cents; floats and bools are refused at
every boundary exactly as fractional cents are refused in the money
module. Swap windows, port-call times and flight departures are
explicit ISO datetimes: a turnaround judged against a window nobody
stated would be a feasibility answer about nothing. Splits that must
sum to a service charge use largest-remainder allocation from
:mod:`linenloop.energy_common`, and ratios are basis points rounded
half away from zero once, via :mod:`linenloop.arithmetic`, so the
module that prices a service and the module that reports on it can
never drift apart.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div
from linenloop.db import Database, Row, utc_now
from linenloop.energy_common import largest_remainder
from linenloop.errors import ValidationError
from linenloop.records import (
    check_transition,
    create_coded,
    fetch_by_code,
    list_select,
    record_status_change,
)
from linenloop.records import insert_child as _insert_child

__all__ = [
    "BLANKET_KINDS",
    "CALL_PURPOSES",
    "ITEM_KINDS",
    "VESSEL_CLASSES",
    "audit",
    "change_status",
    "create_row",
    "get_row",
    "insert_child",
    "largest_remainder",
    "list_rows",
    "minutes_between",
    "moment_text",
    "parse_legs",
    "parse_splits",
    "parse_window",
    "prorated_capacity",
    "ratio_bps",
    "require_cents",
    "require_count",
    "round_div",
    "share_bps_list",
    "stamp",
]

VESSEL_CLASSES = ("cruise", "ferry", "cargo", "offshore", "yacht")
ITEM_KINDS = ("sheet", "duvet", "pillowcase", "towel", "napkin", "uniform", "blanket")
BLANKET_KINDS = ("blanket", "pillow", "headrest_cover", "duvet")
CALL_PURPOSES = ("turnaround", "transit", "provisioning", "layover")
MAX_COUNT = 10_000_000
MAX_CENTS = 10**15
MINUTES_PER_DAY = 1440

_CHILD_TABLES = frozenset(
    {
        "maritime_route_legs",
        "maritime_ship_programme_lines",
        "maritime_turnaround_lines",
        "maritime_billing_lines",
    }
)


def require_count(value: int, field: str, minimum: int = 0, maximum: int = MAX_COUNT) -> int:
    """An exact integer count; bools and floats are not pieces or sets."""
    if type(value) is not int:
        raise ValidationError(f"{field} must be a whole count, not {type(value).__name__}")
    return v.require_int(value, field, minimum, maximum)


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Exact integer USD cents; fractional cents never enter a charge."""
    return v.require_cents_amount(value, field, minimum=minimum, ledger_bound=MAX_CENTS)


def moment_text(moment: datetime) -> str:
    """Stored form of an operator-entered moment: ISO to the minute."""
    return moment.isoformat(timespec="minutes")


def parse_window(
    start_text: str, end_text: str, start_field: str, end_field: str, max_minutes: int
) -> tuple[datetime, datetime, int]:
    """A stated window: both ends explicit, end after start, bounded span."""
    start = v.parse_moment(start_text, start_field)
    end = v.parse_moment(end_text, end_field)
    minutes = minutes_between(start, end)
    if minutes <= 0:
        raise ValidationError(f"{end_field} must be after {start_field}")
    if minutes > max_minutes:
        raise ValidationError(
            f"{start_field}..{end_field} spans {minutes} minutes; "
            f"at most {max_minutes} are accepted"
        )
    return start, end, minutes


def minutes_between(start: datetime, end: datetime) -> int:
    """Whole minutes from ``start`` to ``end``; sub-minute parts refuse."""
    delta = v.naive_utc(end) - v.naive_utc(start)
    seconds = delta.total_seconds()
    if seconds != int(seconds) or int(seconds) % 60 != 0:
        raise ValidationError("times must be stated to the whole minute")
    return int(seconds) // 60


def prorated_capacity(capacity_per_day: int, minutes: int) -> int:
    """Capacity available inside a window, floored to whole pieces.

    A port that can launder ``capacity_per_day`` pieces in a day can
    launder the window's share of that day; the floor is deliberate,
    because rounding up would promise pieces the plant cannot finish
    before embarkation.
    """
    require_count(capacity_per_day, "capacity per day")
    require_count(minutes, "window minutes")
    return capacity_per_day * minutes // MINUTES_PER_DAY


def parse_splits(text: str, field: str = "splits") -> list[tuple[str, int]]:
    """Parse ``payer=weight,payer=weight`` billing splits; duplicates refuse.

    Weights are relative shares, not percentages: ``operator=70,port=30``
    and ``operator=7,port=3`` split identically, and largest-remainder
    allocation makes the cents sum to the service charge either way.
    """
    splits: list[tuple[str, int]] = []
    seen: set[str] = set()
    for part in text.split(","):
        payer, sep, weight_text = part.partition("=")
        payer = payer.strip()
        if not sep or not payer:
            raise ValidationError(f"{field} entries look like payer=weight: {part!r}")
        payer = v.require_code(payer, "payer")
        if payer in seen:
            raise ValidationError(f"{field} names payer {payer} twice")
        seen.add(payer)
        try:
            weight = int(weight_text.strip())
        except ValueError:
            raise ValidationError(f"{field} weight is not a number: {part!r}") from None
        splits.append((payer, require_count(weight, f"{field} weight", 1, 10000)))
    if not splits:
        raise ValidationError(f"{field} must name at least one payer")
    if len(splits) > 20:
        raise ValidationError(f"{field} names more than 20 payers")
    return splits


def parse_legs(text: str) -> list[tuple[str, int]]:
    """Parse ``PORT:dwell_minutes,PORT:dwell_minutes`` route legs in order."""
    legs: list[tuple[str, int]] = []
    seen: set[str] = set()
    for part in text.split(","):
        code, sep, dwell_text = part.partition(":")
        code = code.strip()
        if not sep or not code:
            raise ValidationError(f"legs entries look like PORT:dwell_minutes: {part!r}")
        code = v.require_code(code, "leg port code")
        if code in seen:
            raise ValidationError(f"legs names port {code} twice")
        seen.add(code)
        try:
            dwell = int(dwell_text.strip())
        except ValueError:
            raise ValidationError(f"legs dwell is not a number: {part!r}") from None
        legs.append((code, require_count(dwell, "dwell minutes", 0, MINUTES_PER_DAY * 7)))
    if len(legs) < 2:
        raise ValidationError("legs must name at least the origin and destination ports")
    return legs


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    """Insert one coded maritime row with duplicate check and audit."""
    return create_coded(db, actor, table, entity, label, values, detail)


def insert_child(db: Database, table: str, values: dict[str, object]) -> int:
    """Insert a child/line row; the parent mutation carries the audit."""
    return _insert_child(db, table, values, _CHILD_TABLES)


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
    detail: Mapping[str, object],
) -> None:
    db.audit(actor, action, entity, row_id, dict(detail))


def stamp() -> str:
    return utc_now()


def change_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    code: str,
    target: str,
    transitions: Mapping[str, tuple[str, ...]],
    detail: dict[str, Any] | None = None,
) -> None:
    """Validate a status move against its table, apply it, audit it."""
    check_transition(str(row["status"]), target, dict(transitions), label, code)
    record_status_change(db, actor, table, entity, code, row, target, detail)


def share_bps_list(weights: list[int]) -> list[int]:
    """Basis-point shares of the weights, summing to exactly 10000."""
    return largest_remainder(BPS_WHOLE, weights)
