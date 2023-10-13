"""Shared arithmetic and plumbing for energy optimisation.

The round's five models (tariffs, load shifting, heat recovery,
water reuse, demand response, abatement) all reduce to the same few
exact-integer shapes: milli-kWh at millicents per kWh, basis-point
fractions, minute-of-day windows and coded run rows. They live here
once so rounding cannot drift between a tariff bill and the shift
plan that claims to beat it. Rounding is half-up (half away from
zero for signed values) and happens once, at the final division.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ValidationError
from linenloop.plants import get_plant
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
    record_status_change,
)

MINUTES_PER_DAY = 1440
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def round_div(numerator: int, denominator: int) -> int:
    """``numerator / denominator`` rounded half away from zero."""
    if denominator <= 0:
        raise ValidationError(f"divisor must be positive: {denominator}")
    if numerator >= 0:
        return (2 * numerator + denominator) // (2 * denominator)
    return -round_div(-numerator, denominator)


def ceil_div(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise ValidationError(f"divisor must be positive: {denominator}")
    return -(-numerator // denominator)


def bps_of(amount: int, bps: int) -> int:
    """Basis-point share of an integer amount, rounded half-up."""
    return round_div(amount * bps, 10000)


def require_bps(value: int, field: str, maximum: int = 10000) -> int:
    return v.require_int(value, field, 0, maximum)


def energy_cost_cents(milli_kwh: int, millicents_per_kwh: int) -> int:
    """Milli-kWh at millicents/kWh to cents; signed for penalties."""
    return round_div(milli_kwh * millicents_per_kwh, 1_000_000)


def power_energy_milli_kwh(power_milli_kw: int, minutes: int) -> int:
    """Energy of a constant load: milli-kW for minutes, exact if divisible."""
    return round_div(power_milli_kw * minutes, 60)


def minute_of_day(text: str, field: str = "time") -> int:
    """``HH:MM`` (plus the end-of-day ``24:00``) to minutes since midnight."""
    if text.strip() == "24:00":
        return MINUTES_PER_DAY
    checked = v.require_time(text, field)
    hours, _, minutes = checked.partition(":")
    return int(hours) * 60 + int(minutes)


def clock(minute: int) -> str:
    """Minutes since midnight back to ``HH:MM``; 1440 reads ``24:00``."""
    v.require_int(minute, "minute of day", 0, MINUTES_PER_DAY)
    return f"{minute // 60:02d}:{minute % 60:02d}"


def weekday_mask(text: str, field: str = "weekdays") -> int:
    """``mon,wed,fri`` / ``weekdays`` / ``daily`` to a Mon=bit0 mask."""
    cleaned = text.strip().lower()
    if cleaned in ("daily", "all"):
        return 0b1111111
    if cleaned == "weekdays":
        return 0b0011111
    if cleaned == "weekend":
        return 0b1100000
    mask = 0
    for day in v.parse_weekdays(cleaned, field):
        mask |= 1 << day
    return mask


def mask_names(mask: int) -> str:
    return ",".join(name for day, name in enumerate(WEEKDAY_NAMES) if mask & (1 << day))


def parse_int_spec(text: str, field: str) -> dict[str, int]:
    """Parse ``key=123,key=456`` integer specs; duplicates refused."""
    result: dict[str, int] = {}
    for part in text.split(","):
        key, sep, raw = part.partition("=")
        key = key.strip()
        if not sep or not key:
            raise ValidationError(f"{field} entries look like key=123: {part!r}")
        if key in result:
            raise ValidationError(f"{field} names {key} twice")
        try:
            result[key] = int(raw.strip())
        except ValueError:
            raise ValidationError(f"{field} value is not a number: {part!r}") from None
    if not result:
        raise ValidationError(f"{field} must not be empty")
    return result


def plant_id_for(db: Database, plant_code: str | None) -> int | None:
    return int(get_plant(db, plant_code)["id"]) if plant_code else None


def insert_coded(db: Database, table: str, label: str, values: Mapping[str, Any]) -> int:
    """Insert a coded row after the duplicate check; returns its id.

    Column names are code literals from the caller, never user input,
    so building the column list is safe; values stay bound.
    """
    code = v.require_code(str(values["code"]), f"{label} code")
    ensure_new_code(db, table, code, label)
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    cursor = db.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})",  # noqa: S608
        tuple(values.values()),
    )
    return int(cursor.lastrowid or 0)


def get_coded(db: Database, sql: str, code: str, label: str) -> Row:
    """Fetch one coded row by a caller-written by-code query."""
    return fetch_by_code(db, sql, code, label, f"{label} code")


def list_rows(
    db: Database, table: str, limit: int, status: str | None, statuses: tuple[str, ...]
) -> list[Row]:
    cleaned = v.check_listing(limit, status, statuses) if statuses else None
    if not statuses:
        v.require_int(limit, "limit", 1, 10000)
    return list_coded(db, table, limit, ("status", cleaned) if statuses else ("code", None))


def move_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    status: str,
    transitions: dict[str, tuple[str, ...]],
) -> None:
    """Validate and apply a status move with its audit entry."""
    target = v.require_choice(status, tuple(transitions), "status")
    check_transition(str(row["status"]), target, transitions, label, str(row["code"]))
    record_status_change(db, actor, table, entity, str(row["code"]), row, target)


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


def params_json(params: Mapping[str, object]) -> str:
    return json.dumps(dict(params), sort_keys=True)


def largest_remainder(total: int, weights: Sequence[int]) -> list[int]:
    """Split ``total`` by weights, conserving the total exactly."""
    weight_sum = sum(weights)
    if weight_sum <= 0:
        raise ValidationError("weights must sum to a positive total")
    shares, remainders, allocated = [], [], 0
    for weight in weights:
        base, remainder = divmod(total * weight, weight_sum)
        shares.append(base)
        remainders.append(remainder)
        allocated += base
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for index in order[: total - allocated]:
        shares[index] += 1
    return shares
