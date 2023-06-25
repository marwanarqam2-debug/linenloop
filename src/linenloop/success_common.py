"""Shared customer-success plumbing: quarters, bands, scope resolution.

Every success module needs the same three answers -- which customer
(and optionally which of their contracts) is in scope, what calendar
quarter a label like ``2027-Q1`` covers, and where a 0-100 score sits
-- so they live here once. A contract named for the wrong customer is
refused everywhere through :func:`resolve_scope`, never silently
re-pointed at the contract's owner.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError

_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")

HEALTH_BANDS = ((85, "excellent"), (70, "healthy"), (55, "watch"), (40, "at_risk"), (0, "critical"))
CHURN_BANDS = ((65, "critical"), (40, "high"), (20, "medium"), (0, "low"))


def health_band(score: int) -> str:
    for floor, band in HEALTH_BANDS:
        if score >= floor:
            return band
    return "critical"


def churn_band(points: int) -> str:
    for floor, band in CHURN_BANDS:
        if points >= floor:
            return band
    return "low"


def parse_quarter(label: str) -> tuple[str, date, date]:
    """``2027-Q1`` -> (label, first day, last day); anything else fails."""
    cleaned = label.strip().upper()
    match = _QUARTER_RE.match(cleaned)
    if not match:
        raise ValidationError(f"quarter must look like 2027-Q1: {label!r}")
    year, quarter = int(match.group(1)), int(match.group(2))
    start = date(year, 3 * (quarter - 1) + 1, 1)
    end_month = start.month + 2
    end = date(year, end_month, 28) + timedelta(days=4)
    return cleaned, start, end - timedelta(days=end.day)


def quarter_of(day: date) -> tuple[str, date, date]:
    return parse_quarter(f"{day.year}-Q{(day.month - 1) // 3 + 1}")


def previous_quarter(label: str) -> tuple[str, date, date]:
    _label, start, _end = parse_quarter(label)
    return quarter_of(start - timedelta(days=1))


def resolve_scope(
    db: Database, customer_code: str, contract_code: str | None = None
) -> tuple[Row, Row | None]:
    """Customer row plus optional contract row, ownership checked."""
    customer = get_customer(db, customer_code)
    if not contract_code:
        return customer, None
    contract = get_contract(db, contract_code)
    if str(contract["customer_code"]) != str(customer["code"]):
        raise ConflictError(
            f"contract {contract_code} belongs to {contract['customer_code']},"
            f" not {customer['code']}"
        )
    return customer, contract


def require_open_customer(customer: Row) -> None:
    if customer["status"] == "closed":
        raise ConflictError(f"customer {customer['code']} is closed")


def trailing_period(as_of: str | None, days: int = 90) -> tuple[date, date]:
    """Inclusive trailing window ending on ``as_of`` (default today)."""
    v.require_int(days, "days", 1, 3650)
    end = v.parse_date(as_of, "as of") if as_of else date.today()
    return end - timedelta(days=days - 1), end


def median_int(values: list[int]) -> int | None:
    """Median of a non-empty list, rounded half up to an integer."""
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle] + 1) // 2


def clamp_score(value: float) -> int:
    return max(0, min(100, round(value)))
