"""Shared plumbing for the market round.

Money is integer USD cents and ratios are basis points; floats and
bools are refused at every boundary, exactly as elsewhere. A
multiplier is basis points of the base price (12500 is 1.25x), so a
dynamic price is one exact division, rounded once, half away from
zero via :mod:`linenloop.arithmetic`. Guardrails are a floor and a
cap in basis points of the base, optionally tightened by absolute
cent bounds; the raw multiplied price is clamped into that band and
the clamp is named, never silent.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ValidationError
from linenloop.items import get_item
from linenloop.plants import get_plant, require_active_plant
from linenloop.records import create_coded, fetch_by_code, insert_child, list_select

__all__ = [
    "CHILD_TABLES",
    "TRIGGER_KINDS",
    "apply_multiplier",
    "audit",
    "create_row",
    "customer_row",
    "effective_range",
    "fetch_coded",
    "insert_child_row",
    "list_rows",
    "ranges_overlap",
    "ratio_bps",
    "require_cents",
    "require_multiplier",
    "require_pieces",
    "require_utilisation",
    "resolve_contract",
    "resolve_item",
    "resolve_plant",
    "round_div",
    "stamp",
]

TRIGGER_KINDS = ("demand", "peak", "offpeak", "lead_time")
CHILD_TABLES = frozenset({"market_portfolio_lines"})
MAX_PIECES = 1_000_000
MAX_CENTS = 10**12
MAX_UTILISATION_BPS = 30000
MIN_MULTIPLIER_BPS = 1000
MAX_MULTIPLIER_BPS = 30000


def require_pieces(value: int, field: str, minimum: int = 0) -> int:
    """Whole pieces; bools and floats are not quantities."""
    return v.require_strict_int(value, field, minimum, MAX_PIECES, noun="whole pieces")


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Integer cents; fractional cents never enter a price."""
    return v.require_cents_amount(value, field, minimum, ledger_bound=MAX_CENTS)


def require_utilisation(value: int, field: str = "utilisation bps") -> int:
    """Utilisation in bps; demand may exceed capacity, to 300%."""
    return v.require_strict_int(value, field, 0, MAX_UTILISATION_BPS)


def require_multiplier(value: int, field: str) -> int:
    """A price multiplier or guardrail bound, 0.1x to 3.0x in bps."""
    return v.require_strict_int(value, field, MIN_MULTIPLIER_BPS, MAX_MULTIPLIER_BPS)


def customer_row(db: Database, customer_code: str) -> Row:
    return get_customer(db, customer_code)


def resolve_contract(db: Database, contract_code: str) -> Row:
    return get_contract(db, contract_code)


def resolve_item(db: Database, item_code: str) -> Row:
    return get_item(db, item_code)


def resolve_plant(db: Database, plant_code: str, *, active: bool = False) -> Row:
    return require_active_plant(db, plant_code) if active else get_plant(db, plant_code)


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_by_code(db, f"{select} WHERE x.code = ?", code, label, f"{label} code")


def effective_range(effective_from: str, effective_to: str | None) -> tuple[date, date | None]:
    start = v.parse_date(effective_from, "effective from")
    end = v.parse_date(effective_to, "effective to") if effective_to else None
    if end is not None and end < start:
        raise ValidationError("effective to must not be before effective from")
    return start, end


def ranges_overlap(a_from: date, a_to: date | None, b_from: str, b_to: str | None) -> bool:
    """Inclusive date-range overlap; an open end reaches forever."""
    other_from = date.fromisoformat(b_from)
    other_to = date.fromisoformat(b_to) if b_to else date.max
    return a_from <= other_to and other_from <= (a_to or date.max)


def apply_multiplier(
    base_cents: int,
    multiplier_bps: int,
    floor_bps: int,
    cap_bps: int,
    min_cents: int | None = None,
    max_cents: int | None = None,
) -> tuple[int, int, str]:
    """``(raw, final, clamp_kind)`` for one multiplied base price.

    The guardrail band is the bps floor/cap of the base, tightened
    by any absolute cent bounds. A band whose floor exceeds its cap
    is a guardrail breach in the rule itself and refuses, rather
    than clamping to a price nobody authorised.
    """
    raw = round_div(base_cents * multiplier_bps, BPS_WHOLE)
    lower = round_div(base_cents * floor_bps, BPS_WHOLE)
    upper = round_div(base_cents * cap_bps, BPS_WHOLE)
    if min_cents is not None:
        lower = max(lower, min_cents)
    if max_cents is not None:
        upper = min(upper, max_cents)
    if lower > upper:
        raise ValidationError(
            f"guardrail breach: floor {lower} cents exceeds cap {upper} cents"
            f" for base price {base_cents} cents"
        )
    if raw < lower:
        return raw, lower, "floor"
    if raw > upper:
        return raw, upper, "cap"
    return raw, raw, "none"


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


def insert_child_row(db: Database, table: str, values: Mapping[str, Any]) -> int:
    return insert_child(db, table, dict(values), CHILD_TABLES)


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
