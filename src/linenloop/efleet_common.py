"""Shared plumbing for the electric-fleet round.

Energy is integer watt-hours, power watts, distance metres,
carbon grams and money USD cents; floats and bools are refused at
every boundary, exactly as elsewhere. A tariff rate is cents (or
grams) per kilowatt-hour, so a session cost is one exact division
-- watt-hours times rate over 1000 -- rounded once, half away
from zero via :mod:`linenloop.arithmetic`. State of charge and
state of health are basis points of usable / nameplate capacity.
Vehicle, plant and route codes are validated against their own
registries here, once, so every slice references them the same
way and the efleet tables stay self-contained.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ceil_div, ratio_bps, round_fraction
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.plants import get_plant
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)
from linenloop.routes import get_route
from linenloop.vehicles import get_vehicle

__all__ = [
    "CONNECTORS",
    "audit",
    "carbon_grams",
    "charge_minutes",
    "create_row",
    "energy_cost_cents",
    "fetch_coded",
    "list_rows",
    "minutes_between",
    "moment",
    "moment_out",
    "night_minutes",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_metres",
    "require_power_w",
    "require_wh",
    "resolve_plant_code",
    "resolve_route_code",
    "resolve_vehicle_code",
    "soc_needed_wh",
    "stamp",
    "window_contains",
    "window_intervals",
    "window_minutes",
    "windows_overlap",
]

CONNECTORS = ("ccs", "chademo", "type2", "type1")
MAX_WH = 100_000_000
MAX_POWER_W = 2_000_000
MAX_CENTS = 10**12

require_wh = v.count_checker(0, MAX_WH, noun="whole watt-hours")
require_power_w = v.count_checker(0, MAX_POWER_W, noun="whole watts")
require_metres = v.count_checker(0, 1_000_000_000, noun="whole metres")
require_count = v.count_checker(0, 1_000_000)
require_cents = v.cents_checker(MAX_CENTS, 0)
require_bps = v.bps_checker(BPS_WHOLE)


def energy_cost_cents(energy_wh: int, cents_per_kwh: int) -> int:
    """Exact session cost: Wh x cents/kWh / 1000, rounded once."""
    return round_fraction(Fraction(energy_wh * cents_per_kwh, 1000))


def carbon_grams(energy_wh: int, grams_per_kwh: int) -> int:
    """Exact carbon: Wh x g/kWh / 1000, rounded once, half away."""
    return round_fraction(Fraction(energy_wh * grams_per_kwh, 1000))


def soc_needed_wh(usable_wh: int, from_bps: int, to_bps: int) -> int:
    """Watt-hours to lift charge ``from_bps`` to ``to_bps``.

    Ceiling division: a plan that rounds the energy down would
    promise a departure charge it cannot deliver.
    """
    return ceil_div(usable_wh * (to_bps - from_bps), BPS_WHOLE)


def charge_minutes(energy_wh: int, power_w: int) -> int:
    """Whole minutes to deliver ``energy_wh`` at ``power_w`` (ceil)."""
    return ceil_div(energy_wh * 60, power_w)


def moment(value: str, field: str) -> datetime:
    """An operator moment, normalised to naive UTC for arithmetic."""
    return v.naive_utc(v.parse_moment(value, field))


def moment_out(value: datetime) -> str:
    return v.moment_text(value)


def minutes_between(start: datetime, end: datetime, field: str = "window") -> int:
    minutes = int((end - start).total_seconds()) // 60
    if minutes <= 0:
        raise ValidationError(f"{field} must end after it starts")
    return minutes


def window_minutes(value: str, field: str) -> int:
    """Minutes past midnight for an ``HH:MM`` tariff boundary."""
    cleaned = v.require_time(value, field)
    hours, _, minutes = cleaned.partition(":")
    return int(hours) * 60 + int(minutes)


def window_intervals(start_min: int, end_min: int) -> list[tuple[int, int]]:
    """Minute-of-day intervals; a wrapping window splits in two."""
    if start_min == end_min:
        raise ValidationError("tariff window must not start and end at the same time")
    if start_min < end_min:
        return [(start_min, end_min)]
    return [(start_min, 1440), (0, end_min)]


def window_contains(start_min: int, end_min: int, minute: int) -> bool:
    return any(lo <= minute < hi for lo, hi in window_intervals(start_min, end_min))


def windows_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return any(
        lo < b_hi and b_lo < hi
        for lo, hi in window_intervals(*a)
        for b_lo, b_hi in window_intervals(*b)
    )


def night_minutes(start: datetime, end: datetime) -> int:
    """Minutes of ``[start, end)`` inside 22:00-06:00 night hours."""
    total = 0
    day = start.date() - timedelta(days=1)
    while day <= end.date():
        for lo_hour, hi_hour in ((0, 6), (22, 24)):
            lo = datetime.combine(day, time(lo_hour))
            hi = lo + timedelta(hours=hi_hour - lo_hour)
            overlap = min(end, hi) - max(start, lo)
            if overlap.total_seconds() > 0:
                total += int(overlap.total_seconds()) // 60
        day += timedelta(days=1)
    return total


def resolve_vehicle_code(db: Database, vehicle_code: str) -> Row:
    return get_vehicle(db, vehicle_code)


def resolve_plant_code(db: Database, plant_code: str) -> Row:
    return get_plant(db, plant_code)


def resolve_route_code(db: Database, route_code: str) -> str:
    """A validated route code, or ``""`` when none was named."""
    if not route_code.strip():
        return ""
    return str(get_route(db, route_code)["code"])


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
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, Any]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: dict[str, object],
) -> None:
    audit_row(db, actor, action, entity, row_id, detail)
