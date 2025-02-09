"""Shared plumbing for international operations.

Money is USD cents and duty is exact integer arithmetic: ad-valorem
duty is basis points of the declared value rounded half away from
zero once (the house rule in :mod:`linenloop.arithmetic`), specific
duty is cents per unit times quantity, and the line duty is the
greater of their sum and the tariff's stated minimum. Floats and
bools are refused as money at every boundary.

Nothing country-specific is hardcoded: ISO codes, currencies,
languages, timezones, commodity codes and tariff rates are all
operator-entered data validated for shape only. A timezone must be a
real IANA name resolvable by :mod:`zoneinfo`, because delivery
windows are converted through it exactly, DST included.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, ratio_bps
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ValidationError
from linenloop.records import create_coded, fetch_by_code, insert_child, list_select

__all__ = [
    "CHILD_TABLES",
    "OPEN_END",
    "audit",
    "create_row",
    "duty_cents",
    "get_row",
    "insert_line",
    "language_tag",
    "list_rows",
    "overlaps",
    "placeholders_of",
    "ratio_bps",
    "require_cents",
    "require_timezone",
    "stamp",
]

CHILD_TABLES = frozenset(
    {
        "intl_transfer_lines",
        "intl_transfer_events",
        "intl_declaration_events",
        "intl_template_strings",
        "intl_translations",
        "intl_compliance_lines",
    }
)
# An open-ended effective range compares as ending here; the stored
# value stays '' so exports show "no end stated", never a fake date.
OPEN_END = date(9999, 12, 31)
MAX_CENTS = 10**15
_ISO2_RE = re.compile(r"^[A-Z]{2}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
_PLACEHOLDER_RE = re.compile(r"\{([a-z][a-z0-9_]*)\}")


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Strict integer USD cents; bools and floats are not money."""
    return v.require_cents_amount(value, field, minimum=minimum, ledger_bound=MAX_CENTS)


def require_quantity(value: int, field: str = "quantity") -> int:
    return v.require_strict_int(value, field, 1, 10**9)


def iso2(value: str) -> str:
    cleaned = value.strip().upper()
    if not _ISO2_RE.match(cleaned):
        raise ValidationError(f"iso2 must be two letters: {value!r}")
    return cleaned


def currency_code(value: str) -> str:
    cleaned = value.strip().upper()
    if not _CURRENCY_RE.match(cleaned):
        raise ValidationError(f"currency code must be three letters: {value!r}")
    return cleaned


def language_tag(value: str, field: str = "language") -> str:
    cleaned = value.strip()
    if not _LANGUAGE_RE.match(cleaned):
        raise ValidationError(f"{field} must look like 'fr' or 'ar-EG': {value!r}")
    return cleaned


def require_timezone(value: str, field: str = "timezone") -> str:
    cleaned = value.strip()
    if not cleaned or cleaned.upper() in ("UTC", "GMT"):
        # UTC is a real zone but naming it as a plant timezone hides
        # the local-time question this round exists to answer.
        if cleaned == "UTC":
            return cleaned
        raise ValidationError(f"{field} must be an IANA timezone name: {value!r}")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValidationError(f"{field} is not a known IANA timezone: {value!r}") from None
    return cleaned


def placeholders_of(text: str, field: str = "text") -> tuple[str, ...]:
    """Sorted ``{placeholder}`` names in a template string, checked.

    Braces that do not form a well-formed placeholder are refused:
    a stray ``{`` in a document string would otherwise render
    literally into a customer document without anyone noticing.
    """
    found = _PLACEHOLDER_RE.findall(text)
    residue = _PLACEHOLDER_RE.sub("", text)
    if "{" in residue or "}" in residue:
        raise ValidationError(f"{field} has a malformed placeholder: {text!r}")
    if len(found) != len(set(found)):
        raise ValidationError(f"{field} repeats a placeholder: {text!r}")
    return tuple(sorted(found))


def duty_cents(
    declared_cents: int,
    quantity: int,
    rate_bps: int,
    specific_cents_per_unit: int,
    minimum_duty_cents: int,
) -> int:
    """Exact line duty: max(ad-valorem + specific, minimum), in cents."""
    ad_valorem = bps_amount(declared_cents, rate_bps)
    specific = specific_cents_per_unit * quantity
    return max(ad_valorem + specific, minimum_duty_cents)


def overlaps(start_a: date, end_a: date | None, start_b: date, end_b: date | None) -> bool:
    """Inclusive effective-range overlap; ``None`` is open-ended."""
    return start_a <= (end_b or OPEN_END) and start_b <= (end_a or OPEN_END)


def effective_range(effective_from: str, effective_to: str) -> tuple[date, date | None]:
    """Validate an effective-dated range; '' end means open-ended."""
    start = v.parse_date(effective_from, "effective from")
    if not effective_to.strip():
        return start, None
    end = v.parse_date(effective_to, "effective to")
    if end < start:
        raise ValidationError("effective to must not be before effective from")
    return start, end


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


def insert_line(db: Database, table: str, values: Mapping[str, Any]) -> int:
    return insert_child(db, table, dict(values), CHILD_TABLES)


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
