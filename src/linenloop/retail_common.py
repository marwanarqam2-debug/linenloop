"""Shared plumbing for retail and consumer laundry.

Money is integer USD cents everywhere; floats and bools are refused
at every boundary. Subscription credits and loyalty points are whole
units carried on signed ledgers: the ledger is the truth and the
balance column on the subscription or member is its exact mirror,
checked by doctor. A credit is worth the plan's stated
``credit_value_cents`` against a consumer order; a loyalty point is
worth one cent when burned, in whole hundreds, capped at half the
order subtotal so points discount a bill, never erase it.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_amount, ratio_bps, round_div
from linenloop.errors import ValidationError
from linenloop.records import audit_row as audit
from linenloop.records import (
    child_inserter,
    stamp,
)
from linenloop.records import create_coded as create_row
from linenloop.records import fetch_coded_row as get_row
from linenloop.records import list_select as list_rows

__all__ = [
    "CHILD_TABLES",
    "CREDIT_KINDS",
    "MACHINE_KINDS",
    "MACHINE_STATUSES",
    "MEMBER_STATUSES",
    "ORDER_KINDS",
    "ORDER_SERVICES",
    "ORDER_STATUSES",
    "PAY_TENDERS",
    "PLAN_STATUSES",
    "POINTS_BURN_CAP_BPS",
    "POINTS_BURN_MIN",
    "REFUND_KINDS",
    "STORE_STATUSES",
    "SUBSCRIPTION_STATUSES",
    "TIERS",
    "TILL_MOVEMENT_KINDS",
    "audit",
    "bps_of",
    "create_row",
    "date_text",
    "get_row",
    "insert_child_row",
    "list_rows",
    "parse_day",
    "ratio_bps",
    "require_cents",
    "require_count",
    "round_div",
    "stamp",
    "tier_for",
]

STORE_STATUSES = ("active", "suspended", "closed")
MACHINE_KINDS = ("washer", "dryer", "washer_dryer", "extractor")
MACHINE_STATUSES = ("active", "out_of_service", "retired")
TILL_MOVEMENT_KINDS = ("payout", "drop", "float_in", "float_out")
PLAN_STATUSES = ("active", "retired")
MEMBER_STATUSES = ("active", "suspended", "closed")
SUBSCRIPTION_STATUSES = ("active", "paused", "cancelled")
CREDIT_KINDS = ("grant", "use", "expire", "adjust")
ORDER_KINDS = ("wash_fold", "dry_clean", "press_only", "mixed")
ORDER_SERVICES = ("wash_fold", "dry_clean", "press", "repair", "delivery")
ORDER_STATUSES = ("placed", "received", "washing", "ready", "collected", "cancelled")
PAY_TENDERS = ("cash", "card", "credits")
REFUND_KINDS = ("refund", "chargeback")

# Loyalty tiers by lifetime earned points: (name, threshold, earn bps).
# Earn is one point per 100 cents spent, scaled by the tier multiplier
# and floored, so a part-point is never minted.
TIERS = (
    ("bronze", 0, 10_000),
    ("silver", 1_000, 12_500),
    ("gold", 5_000, 15_000),
    ("platinum", 15_000, 20_000),
)
POINTS_BURN_MIN = 500
POINTS_BURN_CAP_BPS = 5_000

CHILD_TABLES = frozenset(
    {
        "retail_till_movements",
        "retail_cycle_sales",
        "retail_loyalty_ledger",
        "retail_credit_ledger",
        "retail_order_lines",
        "retail_order_payments",
    }
)

insert_child_row = child_inserter(CHILD_TABLES)

MAX_CENTS = 10**15
MAX_COUNT = 10_000_000

require_cents = v.cents_checker(MAX_CENTS)
require_count = v.count_checker(0, MAX_COUNT)


def require_signed(value: int, field: str) -> int:
    """A non-zero signed ledger adjustment, strictly an int."""
    checked = v.require_strict_int(value, field, -MAX_COUNT, MAX_COUNT, noun="whole number")
    if checked == 0:
        raise ValidationError(f"{field} must not be zero")
    return checked


def parse_day(value: str, field: str = "date") -> date:
    return v.parse_date(value, field)


def date_text(day: date) -> str:
    return day.isoformat()


def add_days(day: date, days: int) -> date:
    return day + timedelta(days=days)


def tier_for(lifetime_points: int) -> tuple[str, int, str | None, int]:
    """Tier name, earn multiplier bps, next tier, points to reach it."""
    index = 0
    for candidate, (_tier_name, threshold, _multiplier) in enumerate(TIERS):
        if lifetime_points >= threshold:
            index = candidate
    name, _threshold, multiplier = TIERS[index]
    if index + 1 < len(TIERS):
        next_name, next_threshold, _ = TIERS[index + 1]
        return name, multiplier, next_name, next_threshold - lifetime_points
    return name, multiplier, None, 0


def earn_points(amount_cents: int, lifetime_points: int) -> int:
    """Points minted for a spend: 1 per 100c, tier-scaled, floored."""
    _name, multiplier, _next, _to_next = tier_for(lifetime_points)
    return (amount_cents * multiplier) // (100 * BPS_WHOLE)


def bps_of(amount_cents: int, bps: int) -> int:
    """Basis-point share of cents, rounded once, half away from zero."""
    v.require_int(bps, "basis points", 0, BPS_WHOLE)
    return bps_amount(amount_cents, bps)
