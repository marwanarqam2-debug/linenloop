"""Shared plumbing for the defence and emergency-services round.

Quantities are whole pieces and money is integer USD cents; floats
and bools are refused at every boundary via the strict validators,
exactly as in the events and portal rounds. Ratios are basis points
through :mod:`linenloop.arithmetic`, rounded once, half away from
zero; quantities that must cover people (kit spares) round up via
``ceil_div`` so a deployment is never kitted short by arithmetic.

Dates are operator-supplied ISO days, never read from the clock for
domain decisions, so overdue, late-return and readiness answers
replay exactly in tests and audits. Wearer references and actors are
attribution, not authentication; see
:mod:`linenloop.migrations_defence`.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, ceil_div, ratio_bps, round_div
from linenloop.customers import get_customer
from linenloop.db import Database, Row, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import create_coded, fetch_by_code, insert_child, list_select

__all__ = [
    "CHILD_TABLES",
    "CONTAMINANTS",
    "CONTRACT_KINDS",
    "PROTOCOLS",
    "PROTOCOL_RANK",
    "RELIEF_KINDS",
    "UNIT_KINDS",
    "audit",
    "bps_amount",
    "ceil_div",
    "create_row",
    "customer_row",
    "date_text",
    "fetch_coded",
    "insert_child_row",
    "item_row",
    "list_rows",
    "parse_day",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_pieces",
    "round_div",
    "stamp",
]

UNIT_KINDS = (
    "army",
    "navy",
    "air_force",
    "marines",
    "fire",
    "police",
    "ambulance",
    "civil_defence",
)
# Only these services wear issued uniform sets under a programme;
# a battalion is kitted per deployment instead.
UNIFORM_UNIT_KINDS = ("fire", "police", "ambulance")
CONTRACT_KINDS = ("laundry", "uniform", "decon", "relief_standby")
CONTAMINANTS = ("smoke", "chemical", "biological", "fuel", "sewage", "soot")
# Decon protocols rank: a batch may run a stricter protocol than the
# programme states, never a weaker one.
PROTOCOLS = ("standard", "enhanced", "specialist")
PROTOCOL_RANK = {name: rank + 1 for rank, name in enumerate(PROTOCOLS)}
RELIEF_KINDS = ("flood", "fire", "earthquake", "storm", "epidemic", "conflict")
STOCKPILE_KINDS = ("regional", "unit", "relief")
MOVEMENT_KINDS = ("receipt", "issue", "return", "writeoff")

CHILD_TABLES = frozenset(
    {
        "defence_contract_lines",
        "defence_kit_lines",
        "defence_deployment_lines",
        "defence_programme_lines",
        "defence_issue_lines",
        "defence_stockpile_lines",
        "defence_stockpile_movements",
        "defence_relief_demands",
        "defence_allocation_lines",
        "defence_readiness_lines",
    }
)

MAX_PIECES = 10_000_000
MAX_CENTS = 10**15


def require_pieces(value: int, field: str, minimum: int = 0) -> int:
    """Whole pieces; bools and floats are not quantities."""
    return v.require_strict_int(value, field, minimum, MAX_PIECES, noun="whole pieces")


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Integer USD cents; fractional cents never enter a charge."""
    return v.require_cents_amount(value, field, minimum=minimum, ledger_bound=MAX_CENTS)


def require_bps(value: int, field: str, maximum: int = 10_000) -> int:
    """Strict basis points within an explicit ceiling."""
    return v.require_strict_int(value, field, 0, maximum, noun="basis points")


def parse_day(value: str, field: str) -> date:
    return v.parse_date(value, field)


def date_text(day: date) -> str:
    return day.isoformat()


def add_days(day: date, days: int) -> date:
    return day + timedelta(days=days)


def require_span(starts_on: str, ends_on: str, label: str) -> tuple[date, date]:
    """An inclusive day span; a reversed span fails loudly."""
    start = parse_day(starts_on, f"{label} start")
    end = parse_day(ends_on, f"{label} end")
    if end < start:
        raise ValidationError(f"{label} end must not be before its start: {starts_on}..{ends_on}")
    return start, end


def customer_row(db: Database, code: str) -> Row:
    return get_customer(db, code)


def item_row(db: Database, code: str) -> Row:
    return get_item(db, code)


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    """Fetch one coded defence row through its module's joined select."""
    return fetch_by_code(db, f"{select} WHERE x.code = ?", code, label, f"{label} code")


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


def refuse_duplicate_line(db: Database, table: str, fk: str, fk_id: int, item_id: int) -> None:
    """One line per item per parent; a second line would double-count."""
    if table not in CHILD_TABLES or not fk.isidentifier():
        raise StateError(f"line table {table!r} is not a defence child table")
    row = db.query_one(
        f"SELECT id FROM {table} WHERE {fk} = ? AND item_id = ?",  # noqa: S608
        (fk_id, item_id),
    )
    if row:
        raise ValidationError("that item already has a line on this record")


def contract_line(db: Database, contract_id: int, item_id: int) -> Row | None:
    """The priced contract line for an item, or None if unpriced."""
    return db.query_one(
        "SELECT * FROM defence_contract_lines WHERE contract_id = ? AND item_id = ?",
        (contract_id, item_id),
    )


def require_contract_line(db: Database, contract: Row, item: Row) -> Row:
    """Kits and programmes may only carry items the contract prices.

    An unpriced item would snapshot a made-up value into deployments
    and issues, so the refusal happens where the line is defined.
    """
    line = contract_line(db, int(contract["id"]), int(item["id"]))
    if line is None:
        raise StateError(
            f"item {item['code']} is not priced on contract {contract['code']};"
            " add a contract line first"
        )
    return line
