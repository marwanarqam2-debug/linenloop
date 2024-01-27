"""Shared plumbing for the industrial workwear round.

PPE, personalisation, lockers and home-laundry economics all resolve
the same references (customer, site, contract, wearer, staff) and all
owe the same refusals: a suspended customer takes no new work, a
wearer who has left holds nothing new, a site must belong to the
customer it is named under. Those checks live here once. Money is
integer USD cents everywhere; the only division in the round is the
economics arithmetic, which keeps exact fractions until one defined
rounding point (half-up, matching invoice presentation).
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import StateError, ValidationError
from linenloop.sites import get_site
from linenloop.staff import get_staff
from linenloop.uniforms import get_wearer

# Basis points are the round's ratio unit: 10000 bps is the whole.
BPS_WHOLE = 10000


def active_customer(db: Database, customer_code: str) -> Row:
    """Resolve a customer for new workwear work; suspended/closed refuse."""
    customer = get_customer(db, customer_code)
    if customer["status"] != "active":
        raise StateError(f"customer {customer_code} is {customer['status']}")
    return customer


def active_site(db: Database, customer_code: str, site_code: str) -> Row:
    """Resolve a site under its customer; closed sites take no new work."""
    site = get_site(db, customer_code, site_code)
    if site["status"] != "active":
        raise StateError(f"site {customer_code}/{site_code} is {site['status']}")
    return site


def optional_site(db: Database, customer_code: str, site_code: str | None) -> Row | None:
    """An explicitly named site, resolved and active, or ``None``.

    ``None`` means the record is customer-wide. It is never filled in
    from the wearer or the contract: scope the operator did not state
    is scope the record does not have.
    """
    if site_code is None:
        return None
    return active_site(db, customer_code, site_code)


def active_wearer(db: Database, wearer_code: str) -> Row:
    """Resolve a wearer who may still be issued, assigned or fitted."""
    wearer = get_wearer(db, wearer_code)
    if wearer["status"] != "active":
        raise StateError(f"wearer {wearer_code} has left")
    return wearer


def wearer_of_customer(db: Database, wearer_code: str, customer_code: str) -> Row:
    """An active wearer who belongs to the named customer, or a refusal."""
    wearer = active_wearer(db, wearer_code)
    if wearer["customer_code"] != customer_code:
        raise StateError(
            f"wearer {wearer_code} belongs to {wearer['customer_code']}, not {customer_code}"
        )
    return wearer


def active_staff(db: Database, staff_code: str, field: str = "staff") -> Row:
    """Resolve a staff member who may inspect, test or collect."""
    member = get_staff(db, staff_code)
    if member["status"] != "active":
        raise StateError(f"{field} {staff_code} is {member['status']}")
    return member


def optional_staff(db: Database, staff_code: str | None, field: str = "staff") -> Row | None:
    if staff_code is None:
        return None
    return active_staff(db, staff_code, field)


def contract_of_customer(db: Database, contract_code: str, customer_code: str) -> Row:
    """A contract belonging to the customer; ended contracts refuse."""
    contract = get_contract(db, contract_code)
    if contract["customer_code"] != customer_code:
        raise StateError(
            f"contract {contract_code} belongs to {contract['customer_code']}, not {customer_code}"
        )
    if contract["status"] == "ended":
        raise StateError(f"contract {contract_code} has ended")
    return contract


def require_cents(value: int, field: str, maximum: int = 10**12) -> int:
    """Integer cents, never negative, never a bool or a float in disguise.

    ``bool`` is an ``int`` subclass and a float cent is a fractional
    cent waiting to happen; both are refused rather than coerced,
    because coercion is how a price quietly changes.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer cents: {value!r}")
    return v.require_int(value, field, 0, maximum)


def require_count(value: int, field: str, minimum: int, maximum: int) -> int:
    """A bounded plain integer count, with bool refused as above."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be an integer: {value!r}")
    return v.require_int(value, field, minimum, maximum)


def parse_day(value: str, field: str) -> date:
    return v.parse_date(value, field)


def optional_day(value: str | None, field: str) -> date | None:
    return v.parse_date(value, field) if value is not None else None


def day_plus(day: date, days: int) -> str:
    """ISO date ``days`` after ``day``; the round's only date arithmetic."""
    return (day + timedelta(days=days)).isoformat()


def round_half_up(value: Fraction) -> int:
    """Round an exact fraction to integer cents, halves away from zero.

    Applied once, at presentation of a computed total; intermediate
    economics values stay as fractions so components always sum to
    the total they were derived from.
    """
    if value >= 0:
        return (value.numerator * 2 + value.denominator) // (2 * value.denominator)
    return -round_half_up(-value)


def bps_of(part: int, whole: int) -> int:
    """``part`` as basis points of ``whole``, floored; whole must be > 0.

    Flooring is deliberate for compliance/occupancy rates: a rate
    that rounds up overstates the position an operator acts on.
    """
    if whole <= 0:
        raise ValidationError("basis points need a positive whole")
    return part * BPS_WHOLE // whole


def fraction_text(value: Fraction) -> str:
    """An exact fraction as ``num/den`` (or a plain integer)."""
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def check_date_order(start: date, end: date, start_field: str, end_field: str) -> None:
    if end < start:
        raise ValidationError(f"{end_field} must not be before {start_field}")


def require_reason(reason: str, field: str = "reason") -> str:
    """A stated reason for a decision that overrides the normal path."""
    return v.require_text(reason, field, 500)
