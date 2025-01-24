"""Commodity codes and effective-dated duty/tariff tables.

A commodity code is operator-entered (an HS-style code and the unit
duty is charged per); the system validates its shape, never its
meaning. A tariff rate prices one lane -- origin country, destination
country, commodity -- from an effective date: ad-valorem basis
points of the declared USD value, plus specific cents per unit, with
a stated minimum duty per line. Rates for one lane may not overlap
in time, so the rate in force on a ship date is unique or absent;
absent is reported as absent, never as zero duty.
"""

from __future__ import annotations

import re
from datetime import date
from typing import cast

from linenloop import validation as v
from linenloop.arithmetic import require_bps
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.intl_common import (
    create_row,
    duty_cents,
    effective_range,
    get_row,
    list_rows,
    overlaps,
    require_cents,
    require_quantity,
    stamp,
)
from linenloop.intl_countries import get_country, require_active_country

_COMMODITY_SELECT = "SELECT x.* FROM intl_commodity_codes x"
_TARIFF_SELECT = (
    "SELECT x.*, o.code AS origin_country_code, d.code AS dest_country_code,"
    " k.code AS commodity_code FROM intl_tariff_rates x"
    " JOIN intl_countries o ON o.id = x.origin_country_id"
    " JOIN intl_countries d ON d.id = x.dest_country_id"
    " JOIN intl_commodity_codes k ON k.id = x.commodity_id"
)
UNITS = ("piece", "kg", "litre", "set")
_COMMODITY_RE = re.compile(r"^[0-9]{4}(\.[0-9]{2}){0,3}$")


def commodity_code(value: str) -> str:
    cleaned = value.strip()
    if not _COMMODITY_RE.match(cleaned):
        raise ValidationError(f"commodity code must be 4-10 digits in dotted pairs: {value!r}")
    return cleaned


@mutation
def add_commodity(db: Database, actor: str, code: str, description: str, unit: str) -> Row:
    code = commodity_code(code)
    create_row(
        db,
        actor,
        "intl_commodity_codes",
        "intl_commodity",
        "commodity code",
        {
            "code": code,
            "description": v.require_text(description, "description"),
            "unit": v.require_choice(unit, UNITS, "duty unit"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_commodity(db, code)


def get_commodity(db: Database, code: str) -> Row:
    return get_row(db, _COMMODITY_SELECT, commodity_code(code), "commodity code")


def list_commodities(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, ("active", "retired"))
    return list_rows(db, _COMMODITY_SELECT, "x.code", limit, ("x.status", cleaned))


def require_active_commodity(db: Database, code: str) -> Row:
    commodity = get_commodity(db, code)
    if commodity["status"] != "active":
        raise StateError(f"commodity code {code} is retired; new lines need an active code")
    return commodity


@mutation
def add_tariff(
    db: Database,
    actor: str,
    code: str,
    origin_country: str,
    dest_country: str,
    commodity: str,
    rate_bps: int,
    specific_cents_per_unit: int,
    minimum_duty_cents: int,
    effective_from: str,
    effective_to: str,
    source: str,
) -> Row:
    code = v.require_code(code, "tariff code")
    origin = require_active_country(db, origin_country)
    dest = require_active_country(db, dest_country)
    if int(origin["id"]) == int(dest["id"]):
        raise ValidationError("a tariff lane needs two different countries")
    goods = require_active_commodity(db, commodity)
    # Ad-valorem duty above 100% is a data-entry error, not a tariff.
    require_bps(v.require_strict_int(rate_bps, "rate bps"), "rate bps")
    specific = require_cents(specific_cents_per_unit, "specific duty cents per unit")
    minimum = require_cents(minimum_duty_cents, "minimum duty cents")
    start, end = effective_range(effective_from, effective_to)
    existing = db.query(
        "SELECT code, effective_from, effective_to FROM intl_tariff_rates"
        " WHERE origin_country_id = ? AND dest_country_id = ? AND commodity_id = ?"
        " AND status = 'active'",
        (origin["id"], dest["id"], goods["id"]),
    )
    for other in existing:
        other_start = date.fromisoformat(str(other["effective_from"]))
        other_end = (
            date.fromisoformat(str(other["effective_to"])) if other["effective_to"] else None
        )
        if overlaps(start, end, other_start, other_end):
            raise ConflictError(
                f"tariff {other['code']} already prices {origin_country}->"
                f"{dest_country} {commodity} over an overlapping period"
            )
    create_row(
        db,
        actor,
        "intl_tariff_rates",
        "intl_tariff",
        "tariff rate",
        {
            "code": code,
            "origin_country_id": int(origin["id"]),
            "dest_country_id": int(dest["id"]),
            "commodity_id": int(goods["id"]),
            "rate_bps": rate_bps,
            "specific_cents_per_unit": specific,
            "minimum_duty_cents": minimum,
            "effective_from": start.isoformat(),
            "effective_to": end.isoformat() if end else "",
            "status": "active",
            "source": v.require_text(source, "tariff source"),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "lane": f"{origin_country}->{dest_country}", "commodity": commodity},
    )
    return get_tariff(db, code)


def get_tariff(db: Database, code: str) -> Row:
    return get_row(db, _TARIFF_SELECT, code, "tariff rate")


def list_tariffs(
    db: Database,
    origin_country: str | None = None,
    dest_country: str | None = None,
    commodity: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.check_listing(limit)
    origin_id = int(get_country(db, origin_country)["id"]) if origin_country else None
    dest_id = int(get_country(db, dest_country)["id"]) if dest_country else None
    commodity_id = int(get_commodity(db, commodity)["id"]) if commodity else None
    return list_rows(
        db,
        _TARIFF_SELECT,
        "x.effective_from, x.code",
        limit,
        ("x.origin_country_id", origin_id),
        ("x.dest_country_id", dest_id),
        ("x.commodity_id", commodity_id),
    )


def rate_in_force(
    db: Database,
    origin_country_id: int,
    dest_country_id: int,
    commodity_id: int,
    on: date,
) -> Row | None:
    """The one active rate pricing a lane on a date, or ``None``."""
    return db.query_one(
        "SELECT * FROM intl_tariff_rates WHERE origin_country_id = ?"
        " AND dest_country_id = ? AND commodity_id = ? AND status = 'active'"
        " AND effective_from <= ? AND (effective_to = '' OR effective_to >= ?)"
        " ORDER BY effective_from DESC LIMIT 1",
        (origin_country_id, dest_country_id, commodity_id, on.isoformat(), on.isoformat()),
    )


def duty_quote(
    db: Database,
    origin_country: str,
    dest_country: str,
    commodity: str,
    quantity: int,
    unit_value_cents: int,
    on: str,
) -> dict[str, object]:
    """Price one hypothetical line; no rate in force is a negative answer.

    The quote never invents a zero rate: ``found`` is False and the
    duty fields are absent, so a caller cannot mistake "unpriced"
    for "duty-free". A stated 0 bps rate with no specific or minimum
    duty is genuinely duty-free and quotes zero.
    """
    origin = get_country(db, origin_country)
    dest = get_country(db, dest_country)
    goods = get_commodity(db, commodity)
    qty = require_quantity(quantity)
    unit_value = require_cents(unit_value_cents, "unit value cents")
    when = v.parse_date(on, "quote date")
    declared = qty * unit_value
    rate = rate_in_force(db, int(origin["id"]), int(dest["id"]), int(goods["id"]), when)
    base: dict[str, object] = {
        "origin_country_code": origin_country,
        "dest_country_code": dest_country,
        "commodity_code": commodity,
        "quantity": qty,
        "unit_value_cents": unit_value,
        "declared_cents": declared,
        "on": when.isoformat(),
    }
    if rate is None:
        return {**base, "found": False}
    duty = duty_cents(
        declared,
        qty,
        int(rate["rate_bps"]),
        int(rate["specific_cents_per_unit"]),
        int(rate["minimum_duty_cents"]),
    )
    return {
        **base,
        "found": True,
        "tariff_code": rate["code"],
        "rate_bps": rate["rate_bps"],
        "specific_cents_per_unit": rate["specific_cents_per_unit"],
        "minimum_duty_cents": rate["minimum_duty_cents"],
        "effective_from": rate["effective_from"],
        "duty_cents": duty,
        "landed_cents": declared + duty,
    }


def duty_table(
    db: Database,
    origin_country: str,
    dest_country: str,
    commodity: str,
    unit_value_cents: int,
    quantities: tuple[int, ...],
    on: str,
) -> dict[str, object]:
    """Duty at several quantities for one lane, minimum effects visible.

    Each row is the exact quote for that quantity, so where the
    minimum duty stops binding is read off the table rather than
    estimated. An unpriced lane returns ``found`` False with no
    rows, exactly like a single quote.
    """
    if not quantities:
        raise ValidationError("duty table needs at least one quantity")
    rows: list[dict[str, object]] = []
    for quantity in quantities:
        quote = duty_quote(
            db,
            origin_country,
            dest_country,
            commodity,
            quantity,
            unit_value_cents,
            on,
        )
        if not quote["found"]:
            return {
                "origin_country_code": origin_country,
                "dest_country_code": dest_country,
                "commodity_code": commodity,
                "found": False,
                "rows": [],
            }
        rows.append(
            {
                "quantity": quantity,
                "declared_cents": quote["declared_cents"],
                "duty_cents": quote["duty_cents"],
                "landed_cents": quote["landed_cents"],
                "minimum_binds": cast(int, quote["duty_cents"])
                == cast(int, quote["minimum_duty_cents"])
                and cast(int, quote["minimum_duty_cents"]) > 0,
            }
        )
    return {
        "origin_country_code": origin_country,
        "dest_country_code": dest_country,
        "commodity_code": commodity,
        "found": True,
        "rows": rows,
    }
