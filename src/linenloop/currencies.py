"""Currencies and effective-dated FX rates (preparation only).

The ledger base is USD and stays USD. This module records which
foreign currencies the business is preparing to invoice in and the
rate in force on a date -- foreign units per 1 USD, stored as an
exact fraction with its source -- so a prepared amount can always be
traced to the rate and the day it came from. A rate for a day that
already has one is a conflict, not an overwrite: restating history
by editing a rate would silently change every amount derived from
it. Corrections are a new effective date, stated out loud.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.finance2_common import (
    format_minor,
    minor_to_usd_cents,
    parse_minor,
    parse_rate,
    rate_text,
    require_cents,
    require_currency_code,
    usd_cents_to_minor,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select

CURRENCY_STATUSES = ("active", "retired")
_SELECT = "SELECT * FROM currencies"
_RATE_SELECT = "SELECT * FROM fx_rates"


@mutation
def add_currency(
    db: Database,
    actor: str,
    code: str,
    name: str,
    minor_exponent: int,
    symbol: str = "",
) -> Row:
    """Register a currency. The minor exponent is explicit because it
    is the rounding unit: assuming two decimals for a zero-decimal
    currency would invent fractional units that cannot be paid."""
    code = require_currency_code(code)
    v.require_int(minor_exponent, "minor exponent", 0, 3)
    if code == "USD" and minor_exponent != 2:
        raise ValidationError("USD minor exponent is 2 (cents); the ledger base is fixed")
    ensure_new_code(db, "currencies", code, "currency")
    cursor = db.execute(
        "INSERT INTO currencies (code, name, minor_exponent, symbol, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            minor_exponent,
            v.optional_text(symbol, "symbol", 8),
            actor,
            utc_now(),
        ),
    )
    db.audit(actor, "currency.add", "currency", int(cursor.lastrowid or 0), {"code": code})
    return get_currency(db, code)


def get_currency(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE code = ?", require_currency_code(code), "currency")


def list_currencies(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    checked = v.check_listing(limit, status, CURRENCY_STATUSES)
    return list_select(db, _SELECT, "code", limit, ("status", checked))


@mutation
def retire_currency(db: Database, actor: str, code: str) -> Row:
    currency = get_currency(db, code)
    if currency["status"] != "active":
        raise StateError(f"currency {code} is already {currency['status']}")
    if code == "USD":
        raise StateError("USD is the ledger base and cannot be retired")
    db.execute("UPDATE currencies SET status = 'retired' WHERE id = ?", (currency["id"],))
    db.audit(actor, "currency.retire", "currency", int(currency["id"]), {"code": code})
    return get_currency(db, code)


def require_active_currency(db: Database, code: str) -> Row:
    currency = get_currency(db, code)
    if currency["status"] != "active":
        raise StateError(f"currency {code} is retired")
    return currency


@mutation
def add_fx_rate(
    db: Database,
    actor: str,
    currency_code: str,
    effective_on: str,
    rate: str,
    source: str,
) -> Row:
    """Record the rate in force from ``effective_on`` until superseded."""
    currency = require_active_currency(db, currency_code)
    if currency["code"] == "USD":
        raise ValidationError("USD is the base currency; its rate is 1 by definition")
    day = v.parse_date(effective_on, "effective date")
    fraction = parse_rate(rate)
    existing = db.query_one(
        "SELECT id FROM fx_rates WHERE currency_code = ? AND effective_on = ?",
        (currency["code"], day.isoformat()),
    )
    if existing:
        raise ConflictError(
            f"{currency['code']} already has a rate effective {day.isoformat()};"
            " corrections take a new effective date"
        )
    cursor = db.execute(
        "INSERT INTO fx_rates (currency_code, effective_on, rate_numerator,"
        " rate_denominator, rate_text, source, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            currency["code"],
            day.isoformat(),
            fraction.numerator,
            fraction.denominator,
            rate_text(fraction),
            v.require_text(source, "rate source", 100),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "fx_rate.add",
        "fx_rate",
        int(cursor.lastrowid or 0),
        {
            "currency": currency["code"],
            "effective_on": day.isoformat(),
            "rate": rate_text(fraction),
        },
    )
    return get_fx_rate(db, str(currency["code"]), day.isoformat())


def _rate_row(row: Row) -> Row:
    row["rate"] = rate_text(Fraction(int(row["rate_numerator"]), int(row["rate_denominator"])))
    return row


def get_fx_rate(db: Database, currency_code: str, effective_on: str) -> Row:
    code = require_currency_code(currency_code)
    day = v.parse_date(effective_on, "effective date")
    row = db.query_one(
        _RATE_SELECT + " WHERE currency_code = ? AND effective_on = ?",
        (code, day.isoformat()),
    )
    if row is None:
        raise NotFoundError(f"no {code} rate effective {day.isoformat()}")
    return _rate_row(row)


def list_fx_rates(db: Database, currency_code: str, limit: int = 500) -> list[Row]:
    currency = get_currency(db, currency_code)
    v.require_int(limit, "limit", 1, 10000)
    rows = list_select(
        db,
        _RATE_SELECT,
        "effective_on DESC",
        limit,
        ("currency_code", str(currency["code"])),
    )
    return [_rate_row(row) for row in rows]


def rate_on(db: Database, currency_code: str, on: str) -> Row:
    """The rate in force on ``on``: latest effective on or before it.

    No rate is a typed not-found, never a silent 1.0 -- converting at
    par because nobody recorded a rate would misstate the amount by
    exactly the amount nobody checked.
    """
    currency = get_currency(db, currency_code)
    day = v.parse_date(on, "rate date")
    if currency["code"] == "USD":
        return {
            "currency_code": "USD",
            "effective_on": day.isoformat(),
            "rate_numerator": 1,
            "rate_denominator": 1,
            "rate_text": "1",
            "rate": "1",
            "source": "ledger base",
        }
    row = db.query_one(
        _RATE_SELECT + " WHERE currency_code = ? AND effective_on <= ?"
        " ORDER BY effective_on DESC LIMIT 1",
        (currency["code"], day.isoformat()),
    )
    if row is None:
        raise NotFoundError(f"no {currency['code']} rate in force on {day.isoformat()}")
    return _rate_row(row)


def rate_fraction(row: Row) -> Fraction:
    return Fraction(int(row["rate_numerator"]), int(row["rate_denominator"]))


def convert(db: Database, currency_code: str, usd_cents: int, on: str) -> dict[str, Any]:
    """Preview a conversion at the rate in force, without storing it."""
    currency = require_active_currency(db, currency_code)
    amount = require_cents(usd_cents, "usd amount")
    rate = rate_on(db, str(currency["code"]), on)
    exponent = int(currency["minor_exponent"])
    minor = usd_cents_to_minor(amount, rate_fraction(rate), exponent)
    return {
        "currency_code": currency["code"],
        "minor_exponent": exponent,
        "usd_cents": amount,
        "foreign_minor": minor,
        "foreign_amount": format_minor(minor, exponent),
        "rate": rate["rate"],
        "rate_effective_on": rate["effective_on"],
        "round_trip_usd_cents": minor_to_usd_cents(minor, rate_fraction(rate), exponent),
    }


def convert_foreign(
    db: Database, currency_code: str, foreign_amount: str, on: str
) -> dict[str, Any]:
    """Preview a foreign amount in USD cents at the rate in force.

    The amount is a decimal string at the currency's own exponent:
    fractional minor units are refused, exactly as fractional cents
    are in the base currency.
    """
    currency = require_active_currency(db, currency_code)
    exponent = int(currency["minor_exponent"])
    minor = parse_minor(foreign_amount, exponent, "foreign amount")
    rate = rate_on(db, str(currency["code"]), on)
    return {
        "currency_code": currency["code"],
        "minor_exponent": exponent,
        "foreign_minor": minor,
        "foreign_amount": format_minor(minor, exponent),
        "usd_cents": minor_to_usd_cents(minor, rate_fraction(rate), exponent),
        "rate": rate["rate"],
        "rate_effective_on": rate["effective_on"],
    }
