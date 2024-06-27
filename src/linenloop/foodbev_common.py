"""Shared plumbing for the food-and-beverage vertical.

Restaurant programmes, chef wear, hygiene audits, soil grading, loss
tracking, menu seasons and group billing all anchor on the same
existing entities -- customer, site, item, wearer, contract -- and
share one arithmetic posture: pieces are integers (ceiling division,
because half a napkin is a napkin), money is USD integer cents
(half-up exactly once, via :mod:`linenloop.arithmetic`), and splits
use cumulative rounding so shares always sum to the total. Floats
and bools are refused where counts or cents belong; nothing clamps
or defaults silently.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, ceil_div, ratio_bps, round_div
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import StateError, ValidationError
from linenloop.items import get_item
from linenloop.money import MAX_CENTS
from linenloop.records import fetch_by_code
from linenloop.sites import get_site
from linenloop.uniforms import get_wearer

__all__ = [
    "active_customer",
    "active_item",
    "active_site",
    "active_wearer",
    "bps_amount",
    "ceil_div",
    "covers_in_period",
    "fetch_audit",
    "fetch_group",
    "fetch_programme",
    "par_pieces",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "round_div",
    "service_days_in_period",
    "split_cumulative",
]

PROGRAMME_SELECT = (
    "SELECT p.*, cu.code AS customer_code, s.code AS site_code,"
    " ct.code AS contract_code FROM fb_programmes p"
    " JOIN customers cu ON cu.id = p.customer_id"
    " JOIN customer_sites s ON s.id = p.site_id"
    " LEFT JOIN contracts ct ON ct.id = p.contract_id"
)
GROUP_SELECT = (
    "SELECT g.*, cu.code AS billing_customer_code FROM restaurant_groups g"
    " JOIN customers cu ON cu.id = g.billing_customer_id"
)
AUDIT_SELECT = (
    "SELECT a.*, cu.code AS customer_code, s.code AS site_code,"
    " p.code AS programme_code FROM hygiene_audits a"
    " JOIN customers cu ON cu.id = a.customer_id"
    " JOIN customer_sites s ON s.id = a.site_id"
    " LEFT JOIN fb_programmes p ON p.id = a.programme_id"
)


def require_count(value: int, field: str, minimum: int = 0, maximum: int = 1000000) -> int:
    """An integer count; floats and bools are refused, never truncated."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be a whole number: {value!r}")
    return v.require_int(value, field, minimum, maximum)


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Integer USD cents within the ledger bound; floats are unusable."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer cents: {value!r}")
    if abs(value) > MAX_CENTS:
        raise ValidationError(f"{field} is unreasonably large: {value}")
    return v.require_int(value, field, minimum=minimum)


def require_bps(value: int, field: str, maximum: int = 10000) -> int:
    return require_count(value, field, 0, maximum)


def active_customer(db: Database, code: str) -> Row:
    customer = get_customer(db, code)
    if customer["status"] != "active":
        raise StateError(f"customer {code} is {customer['status']}; catering work needs active")
    return customer


def active_site(db: Database, customer_code: str, site_code: str) -> Row:
    """The site, checked to belong to this customer and be open."""
    active_customer(db, customer_code)
    site = get_site(db, customer_code, site_code)
    if site["status"] != "active":
        raise StateError(f"site {customer_code}/{site_code} is {site['status']}")
    return site


def active_item(db: Database, code: str, categories: tuple[str, ...] | None = None) -> Row:
    item = get_item(db, code)
    if item["status"] != "active":
        raise StateError(f"item {code} is {item['status']}; new catering lines need active")
    if categories is not None and item["category"] not in categories:
        allowed = ", ".join(categories)
        raise ValidationError(f"item {code} is a {item['category']}; expected one of {allowed}")
    return item


def active_wearer(db: Database, code: str, customer_id: int, site_id: int) -> Row:
    """A wearer of this customer/site: chef wear is personal, so a
    wearer borrowed from another restaurant is a data error, not a
    convenience."""
    wearer = get_wearer(db, code)
    if wearer["status"] != "active":
        raise StateError(f"wearer {code} is {wearer['status']}")
    if int(wearer["customer_id"]) != customer_id:
        raise StateError(f"wearer {code} belongs to customer {wearer['customer_code']}")
    if wearer["site_id"] is not None and int(wearer["site_id"]) != site_id:
        raise StateError(f"wearer {code} belongs to site {wearer['site_code']}")
    return wearer


def fetch_programme(db: Database, code: str) -> Row:
    return fetch_by_code(db, PROGRAMME_SELECT + " WHERE p.code = ?", code, "programme")


def fetch_group(db: Database, code: str) -> Row:
    return fetch_by_code(db, GROUP_SELECT + " WHERE g.code = ?", code, "restaurant group")


def fetch_audit(db: Database, code: str) -> Row:
    return fetch_by_code(db, AUDIT_SELECT + " WHERE a.code = ?", code, "hygiene audit")


def par_pieces(
    covers_per_day: int, pieces_per_cover_milli: int, par_days: int, buffer_bps: int
) -> int:
    """Par stock for one line: daily demand over the par window, buffered.

    Demand is ``covers * milli-pieces-per-cover`` rounded up once;
    the buffer is applied to the window total and rounded up again,
    because stocking 99.2 napkins stocks 99.
    """
    daily = ceil_div(covers_per_day * pieces_per_cover_milli, 1000)
    window = daily * par_days
    return ceil_div(window * (10000 + buffer_bps), 10000)


def split_cumulative(total_cents: int, weights: list[int]) -> list[int]:
    """Split ``total_cents`` by weights; shares sum to the total exactly.

    Cumulative rounding: each share is the rounded running total
    minus what earlier shares already took, so the last share
    absorbs the rounding residue instead of losing a cent.
    """
    if any(weight < 0 for weight in weights):
        raise ValidationError("split weights must not be negative")
    whole = sum(weights)
    if whole <= 0:
        raise ValidationError("split weights must sum to a positive total")
    shares: list[int] = []
    taken = 0
    running = 0
    for weight in weights:
        running += weight
        cumulative = round_div(total_cents * running, whole)
        shares.append(cumulative - taken)
        taken = cumulative
    return shares


def service_days_in_period(weekdays: str, start: date, end: date) -> int:
    """How many of the programme's service weekdays fall in a period."""
    if end < start:
        raise ValidationError("period end must not be before period start")
    if (end - start).days > 366:
        raise ValidationError("period spans more than a year; split the run")
    wanted = set(v.parse_weekdays(weekdays, "service weekdays"))
    days = 0
    day = start
    while day <= end:
        if day.weekday() in wanted:
            days += 1
        day += timedelta(days=1)
    return days


def covers_in_period(covers_per_day: int, weekdays: str, start: date, end: date) -> int:
    return covers_per_day * service_days_in_period(weekdays, start, end)
