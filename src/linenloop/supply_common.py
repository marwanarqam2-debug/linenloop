"""Shared plumbing for the supply-chain round.

Dock scheduling, cross-dock flow, returns grading and the trolley
fleet all speak the same small vocabulary: strict UTC timestamps
entered explicitly by the operator (never defaulted to "now", so a
backdated check-in is a stated fact, not a silent correction),
integer cents and quantities with floats and booleans refused at
the boundary, and references to plants, suppliers, customers,
vehicles, carriers, routes and items resolved by code against the
existing tables. Those rules live here once; the entity modules
own their state machines.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import fetch_by_code

_MOMENT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$")


def parse_moment(value: str, field: str) -> datetime:
    """A strict ``YYYY-MM-DDTHH:MM[:SS]`` UTC moment.

    A bare date, a timezone offset or a space separator is refused:
    dock and dwell arithmetic must not guess which midnight or which
    offset the operator meant.
    """
    cleaned = value.strip()
    if not _MOMENT_RE.match(cleaned):
        raise ValidationError(f"{field} must be a UTC datetime (YYYY-MM-DDTHH:MM): {value!r}")
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        raise ValidationError(
            f"{field} must be a UTC datetime (YYYY-MM-DDTHH:MM): {value!r}"
        ) from None


def format_moment(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def moment_text(value: str, field: str) -> str:
    """Validated moment normalised to seconds for storage/comparison."""
    return format_moment(parse_moment(value, field))


def minutes_between(start: datetime, end: datetime) -> int:
    """Whole minutes from ``start`` to ``end`` (negative when reversed)."""
    return int((end - start).total_seconds()) // 60


def require_quantity(value: int, field: str, minimum: int, maximum: int) -> int:
    """An integer quantity; floats and booleans are not quantities."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be a whole number: {value!r}")
    return v.require_int(value, field, minimum, maximum)


def require_cents(value: int, field: str, maximum: int = 100_000_000) -> int:
    """Integer USD cents, never negative, never a float in disguise."""
    return require_quantity(value, field, 0, maximum)


def bps(part: int, whole: int) -> int:
    """Basis points of ``part`` in ``whole``; an empty whole is zero."""
    if whole <= 0:
        return 0
    return part * 10000 // whole


def ceil_div(numerator: int, denominator: int) -> int:
    return -(-numerator // denominator)


def time_minutes(value: str, field: str) -> int:
    """Minutes after midnight for an ``HH:MM`` wall-clock time."""
    cleaned = v.require_time(value, field)
    hours, _, minutes = cleaned.partition(":")
    return int(hours) * 60 + int(minutes)


def _ref(
    db: Database,
    table_sql: str,
    code: str,
    label: str,
    field: str,
    active_status: str | None,
) -> Row:
    row = fetch_by_code(db, table_sql, code, label, field)
    if active_status is not None and str(row["status"]) != active_status:
        raise StateError(f"{label} {code} is {row['status']}; this needs {active_status}")
    return row


def plant_ref(db: Database, code: str, *, active: bool = True) -> Row:
    return _ref(
        db,
        "SELECT * FROM plants WHERE code = ?",
        code,
        "plant",
        "plant code",
        "active" if active else None,
    )


def supplier_ref(db: Database, code: str, *, active: bool = True) -> Row:
    return _ref(
        db,
        "SELECT * FROM suppliers WHERE code = ?",
        code,
        "supplier",
        "supplier code",
        "active" if active else None,
    )


def customer_ref(db: Database, code: str, *, active: bool = True) -> Row:
    return _ref(
        db,
        "SELECT * FROM customers WHERE code = ?",
        code,
        "customer",
        "customer code",
        "active" if active else None,
    )


def vehicle_ref(db: Database, code: str, *, active: bool = True) -> Row:
    return _ref(
        db,
        "SELECT * FROM vehicles WHERE code = ?",
        code,
        "vehicle",
        "vehicle code",
        "active" if active else None,
    )


def carrier_ref(db: Database, code: str, *, active: bool = True) -> Row:
    return _ref(
        db,
        "SELECT * FROM carriers WHERE code = ?",
        code,
        "carrier",
        "carrier code",
        "active" if active else None,
    )


def route_ref(db: Database, code: str) -> Row:
    return _ref(db, "SELECT * FROM routes WHERE code = ?", code, "route", "route code", None)


def item_ref(db: Database, code: str, *, active: bool = True) -> Row:
    return _ref(
        db,
        "SELECT * FROM items WHERE code = ?",
        code,
        "item",
        "item code",
        "active" if active else None,
    )


def purchase_order_ref(db: Database, code: str) -> Row:
    return _ref(
        db,
        "SELECT * FROM purchase_orders WHERE code = ?",
        code,
        "purchase order",
        "purchase order code",
        None,
    )


def delivery_ref(db: Database, code: str) -> Row:
    return _ref(
        db,
        "SELECT * FROM deliveries WHERE code = ?",
        code,
        "delivery",
        "delivery code",
        None,
    )


def transfer_ref(db: Database, code: str) -> Row:
    return _ref(
        db,
        "SELECT * FROM transfers WHERE code = ?",
        code,
        "transfer",
        "transfer code",
        None,
    )


def exactly_one_ref(
    kind: str, refs: dict[str, str | None], allowed: tuple[str, ...], field: str
) -> str:
    """Validate a kind/reference pair: the named ref, and only it, is set.

    ``refs`` maps every reference name the caller accepts to the code
    supplied (or ``None``). The kind must be one of ``allowed`` and
    must name exactly the reference that is present, so a record can
    never claim to be a supplier delivery while pointing at a
    customer.
    """
    checked = v.require_choice(kind, allowed, field)
    present = [name for name, code in refs.items() if code]
    if present != [checked]:
        raise ConflictError(
            f"{field} {checked} needs exactly the {checked} reference;"
            f" got {', '.join(present) if present else 'none'}"
        )
    return checked


def optional_ref_id(row: Row | None) -> int | None:
    return int(row["id"]) if row is not None else None


def add_minutes(moment: datetime, minutes: int) -> datetime:
    return moment + timedelta(minutes=minutes)
