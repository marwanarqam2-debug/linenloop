"""Shared plumbing for the hospitality vertical.

Occupancy, banqueting, towel programmes and seasonal staffing all
join the same existing entities (customer, site, plant, item, room
type) and repeat the same exact-integer arithmetic: ceiling division
for pieces (half a sheet is a sheet), basis points for rates, and
half-up rounding only where money is presented. Those rules live
here once so a rate cannot be computed two ways in two modules.
Nothing here clamps or defaults: a float where cents belong, a
retired item, a room type from another site -- all fail loudly.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.plants import require_active_plant
from linenloop.records import check_transition
from linenloop.sites import get_site

# Tables whose status column this module may move; identifiers cannot
# be bound parameters, so the set is closed and checked.
_STATUS_TABLES = frozenset(
    {
        "occupancy_forecasts",
        "event_packages",
        "event_orders",
        "event_bills",
        "towel_programmes",
        "towel_exchange_points",
        "towel_counts",
        "season_profiles",
        "staffing_plans",
    }
)
_DERIVED_CODE_TABLES = frozenset({"towel_exchanges", "towel_counts", "event_tasks"})


def ceil_div(numerator: int, denominator: int) -> int:
    """Exact ceiling division for non-negative numerators."""
    if denominator <= 0:
        raise ValidationError("ceiling division needs a positive denominator")
    if numerator < 0:
        raise ValidationError("ceiling division needs a non-negative numerator")
    return -(-numerator // denominator)


def bps_of(part: int, whole: int) -> int | None:
    """``part`` as basis points of ``whole``, half-up; None if undefined.

    A zero denominator is reported as undefined rather than dressed
    up as 0% or 100%: a loss rate with nothing issued is not zero,
    it is unknown, and callers must say so.
    """
    if whole == 0:
        return None
    if whole < 0:
        raise ValidationError("basis-point denominator must not be negative")
    scaled = Fraction(part * 10000, whole)
    return round_half_up(scaled)


def round_half_up(value: Fraction) -> int:
    """Round a fraction to an integer, halves away from zero."""
    if value >= 0:
        return (value.numerator * 2 + value.denominator) // (2 * value.denominator)
    return -round_half_up(-value)


def require_count(value: int, field: str, minimum: int = 0, maximum: int = 1000000) -> int:
    """An integer count; floats and bools are refused, never truncated."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be a whole number: {value!r}")
    return v.require_int(value, field, minimum, maximum)


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Integer USD cents; a float amount is unusable input, not rounded."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer cents: {value!r}")
    return v.require_int(value, field, minimum=minimum)


def require_bps(value: int, field: str, maximum: int = 10000) -> int:
    return require_count(value, field, 0, maximum)


def date_range(start: date, end: date, max_days: int, field: str = "period") -> list[date]:
    """Inclusive dates in a period, bounded so a typo cannot fan out."""
    if end < start:
        raise ValidationError(f"{field} end must not be before its start")
    days = (end - start).days + 1
    if days > max_days:
        raise ValidationError(f"{field} spans {days} days; at most {max_days} allowed")
    return [start + timedelta(days=offset) for offset in range(days)]


def parse_period_bounded(
    period_start: str, period_end: str, max_days: int
) -> tuple[date, date, list[date]]:
    start, end = v.parse_period(period_start, period_end)
    return start, end, date_range(start, end, max_days)


def require_moment(value: str, field: str) -> str:
    """An ISO datetime normalised to ``YYYY-MM-DDTHH:MM`` for ordering."""
    moment = v.parse_moment(value, field)
    if moment.second or moment.microsecond:
        raise ValidationError(f"{field} must be to the minute: {value!r}")
    return moment.strftime("%Y-%m-%dT%H:%M")


def require_active_customer(db: Database, code: str) -> Row:
    customer = get_customer(db, code)
    if customer["status"] != "active":
        raise StateError(f"customer {code} is {customer['status']}; hospitality work needs active")
    return customer


def require_active_site(db: Database, customer_code: str, site_code: str) -> Row:
    site = get_site(db, customer_code, site_code)
    if site["status"] != "active":
        raise StateError(f"site {customer_code}/{site_code} is {site['status']}")
    return site


def require_customer_site_plant(
    db: Database, customer_code: str, site_code: str, plant_code: str
) -> tuple[Row, Row, Row]:
    """The three anchors every hospitality record hangs from, all active."""
    customer = require_active_customer(db, customer_code)
    site = require_active_site(db, customer_code, site_code)
    plant = require_active_plant(db, plant_code)
    return customer, site, plant


def require_active_item(db: Database, code: str) -> Row:
    item = get_item(db, code)
    if item["status"] != "active":
        raise StateError(f"item {code} is {item['status']}; new hospitality lines need active")
    return item


def require_room_type(db: Database, code: str, customer_id: int, site_id: int) -> Row:
    """A room type that belongs to this customer/site and is active.

    Room types are the round-N par model; hospitality builds on them
    rather than re-declaring rooms, but a forecast for one property
    must never borrow another property's room stock.
    """
    row = db.query_one(
        "SELECT rt.*, c.code AS customer_code, s.code AS site_code FROM room_types rt"
        " JOIN customers c ON c.id = rt.customer_id"
        " LEFT JOIN customer_sites s ON s.id = rt.site_id WHERE rt.code = ?",
        (v.require_code(code, "room type code"),),
    )
    if row is None:
        raise NotFoundError(f"no such room type: {code}")
    if int(row["customer_id"]) != customer_id:
        raise StateError(f"room type {code} belongs to customer {row['customer_code']}")
    if row["site_id"] is not None and int(row["site_id"]) != site_id:
        raise StateError(f"room type {code} belongs to site {row['site_code']}")
    if row["status"] != "active":
        raise StateError(f"room type {code} is {row['status']}")
    return row


def derived_code(db: Database, table: str, prefix: str) -> str:
    """Next ``PREFIX-0001`` code for a table, skipping collisions."""
    if table not in _DERIVED_CODE_TABLES:
        raise StateError(f"table {table} does not take derived codes")
    row = db.query_one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
    number = int(row["n"]) + 1 if row else 1
    while True:
        code = f"{prefix}-{number:04d}"
        if not db.query_one(f"SELECT id FROM {table} WHERE code = ?", (code,)):  # noqa: S608
            return code
        number += 1


def move_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    row: Row,
    code: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    extra: dict[str, object] | None = None,
    detail: dict[str, object] | None = None,
) -> None:
    """Validate and apply a status move, with optional stamp columns.

    ``extra`` keys are column names from code literals, validated as
    plain identifiers; every value is bound. The audit action is
    ``<entity>.status`` unless the caller names a richer detail.
    """
    if table not in _STATUS_TABLES:
        raise StateError(f"table {table} is not a hospitality status table")
    current = str(row["status"])
    check_transition(current, target, transitions, entity.replace("_", " "), code)
    assignments = ["status = ?"]
    params: list[object] = [target]
    for column, value in (extra or {}).items():
        if not column.isidentifier():
            raise StateError(f"status stamp column {column!r} is not a plain identifier")
        assignments.append(f"{column} = ?")
        params.append(value)
    params.append(row["id"])
    db.execute(f"UPDATE {table} SET {', '.join(assignments)} WHERE id = ?", tuple(params))  # noqa: S608
    db.audit(
        actor,
        f"{entity}.status",
        entity,
        int(row["id"]),
        detail if detail is not None else {"code": code, "from": current, "to": target},
    )


def audit_create(
    db: Database, actor: str, entity: str, row_id: int, detail: dict[str, object]
) -> None:
    db.audit(actor, f"{entity}.create", entity, row_id, detail)
