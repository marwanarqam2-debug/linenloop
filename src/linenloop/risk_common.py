"""Shared plumbing for the risk & insurance area.

Scoring bands, calendar arithmetic, ageing buckets and reference
resolution live here once so the register, continuity, insurance,
audit and compliance modules cannot drift apart on what "overdue",
"high" or "quarterly" means. Money is USD cents throughout; dates are
ISO calendar dates; nothing here names a jurisdiction or a specific
external rule -- obligations are described generically by the operator.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from linenloop.plants import get_plant
from linenloop.staff import get_staff

# Likelihood and impact are each scored 1..5; the product is the score.
SCORE_MIN, SCORE_MAX = 1, 25
SEVERITIES = ("observation", "minor", "major", "critical")
FREQUENCY_MONTHS = {"monthly": 1, "quarterly": 3, "semiannual": 6, "annual": 12, "biennial": 24}
FREQUENCIES = ("weekly", *FREQUENCY_MONTHS)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def score(likelihood: int, impact: int) -> int:
    """Likelihood x impact, each 1..5, validated at the boundary."""
    v.require_int(likelihood, "likelihood", 1, 5)
    v.require_int(impact, "impact", 1, 5)
    return likelihood * impact


def band(value: int) -> str:
    """Heat-map band for a 1..25 score."""
    v.require_int(value, "score", SCORE_MIN, SCORE_MAX)
    if value >= 20:
        return "extreme"
    if value >= 12:
        return "high"
    if value >= 6:
        return "medium"
    return "low"


def add_months(day: date, months: int) -> date:
    """``day`` shifted by whole months, clamping to the month's last day."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def advance(day: date, frequency: str, steps: int = 1) -> date:
    """The due date ``steps`` occurrences after ``day`` for a frequency."""
    frequency = v.require_choice(frequency, FREQUENCIES, "frequency")
    if frequency == "weekly":
        return day + timedelta(days=7 * steps)
    return add_months(day, FREQUENCY_MONTHS[frequency] * steps)


def ageing_bucket(days_overdue: int) -> str:
    """Shared overdue-age bucket label (negative means not yet due)."""
    if days_overdue <= 0:
        return "not_due"
    if days_overdue <= 7:
        return "1_7_days"
    if days_overdue <= 30:
        return "8_30_days"
    if days_overdue <= 90:
        return "31_90_days"
    return "over_90_days"


AGEING_BUCKETS = ("not_due", "1_7_days", "8_30_days", "31_90_days", "over_90_days")


def percent(numerator: int, denominator: int) -> float | None:
    """Percentage to two decimals, or None when the base is zero."""
    if denominator == 0:
        return None
    return round(100 * numerator / denominator, 2)


def require_sha256(value: str, field: str = "sha256") -> str:
    cleaned = value.strip().lower()
    if not _SHA256_RE.match(cleaned):
        raise ValidationError(f"{field} must be 64 lowercase hex characters: {value!r}")
    return cleaned


def optional_staff_id(db: Database, staff_code: str | None) -> int | None:
    return int(get_staff(db, staff_code)["id"]) if staff_code else None


def optional_plant_id(db: Database, plant_code: str | None) -> int | None:
    return int(get_plant(db, plant_code)["id"]) if plant_code else None


def linked_id(db: Database, table: str, code: str | None, label: str) -> int | None:
    """Resolve an optional coded link (incident, action, asset, document).

    Table names are code literals from the callers in this area, never
    user input; the code itself is always a bound parameter.
    """
    if not code:
        return None
    row = db.query_one(
        f"SELECT id FROM {table} WHERE code = ?",  # noqa: S608
        (v.require_code(code, f"{label} code"),),
    )
    if row is None:
        raise ConflictError(f"no such {label}: {code}")
    return int(row["id"])


def as_of_date(as_of: str | None) -> date:
    return v.parse_date(as_of, "as of") if as_of else date.today()
