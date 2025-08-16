"""Shared plumbing for the construction and trades round.

Money is integer USD cents and ratios are basis points; floats and
bools are refused at every boundary via the bound checkers below.
Soil classes carry the wash surcharge in basis points of the base
charge, so a contaminated load is priced by one exact division,
rounded once, half away from zero via
:mod:`linenloop.arithmetic`. The record shapes -- coded create,
fetch, status move, child insert, audit -- are the shared ones in
:mod:`linenloop.records`; this module only binds the round's
vocabularies, bounds and resolvers.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import bps_share, ceil_div, ratio_bps
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import ConflictError
from linenloop.items import get_item
from linenloop.plants import get_plant, require_active_plant
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
    stamp,
)

__all__ = [
    "CHILD_TABLES",
    "PHASES",
    "PPE_KINDS",
    "PPE_PROFILES",
    "SOIL_CLASSES",
    "SOIL_SURCHARGE_BPS",
    "TRADES",
    "audit_row",
    "bps_share",
    "ceil_div",
    "create_row",
    "customer_row",
    "fetch_coded",
    "insert_child_row",
    "item_row",
    "list_rows",
    "move_status",
    "plant_row",
    "ratio_bps",
    "require_active_row",
    "require_bps",
    "require_cents",
    "require_count",
    "require_soil",
    "shift_days",
    "stamp",
]

PHASES = ("groundworks", "structure", "fitout", "commissioning", "maintenance")
TRADES = (
    "groundworks",
    "bricklaying",
    "carpentry",
    "electrical",
    "plumbing",
    "steel",
    "roofing",
    "plastering",
    "general",
)
SOIL_CLASSES = ("light", "standard", "heavy", "contaminated")
# Wash surcharge over the base charge, in basis points of it.
SOIL_SURCHARGE_BPS = {"light": 0, "standard": 500, "heavy": 1500, "contaminated": 4000}
PPE_PROFILES = ("standard", "hi_vis", "respirator", "harness")
PPE_KINDS = ("hi_vis", "helmet", "gloves", "boots", "respirator", "harness")
CHILD_TABLES = frozenset({"construction_cost_allocations"})

require_cents = v.cents_checker(10**12, default_minimum=0)
require_count = v.count_checker(0, 1_000_000, noun="whole pieces")
require_bps = v.bps_checker(10_000)
insert_child_row = child_inserter(CHILD_TABLES)


def require_soil(value: str) -> str:
    """A validated soil/contamination class."""
    return v.require_choice(value, SOIL_CLASSES, "soil class")


def shift_days(day: date, days: int) -> date:
    """``day`` moved by a whole cadence of days."""
    return day + timedelta(days=days)


def customer_row(db: Database, customer_code: str) -> Row:
    return get_customer(db, customer_code)


def plant_row(db: Database, plant_code: str, *, active: bool = False) -> Row:
    return require_active_plant(db, plant_code) if active else get_plant(db, plant_code)


def item_row(db: Database, item_code: str) -> Row:
    return get_item(db, item_code)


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
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


def require_segregated(actor: str, *others: str, what: str) -> None:
    """Segregation of duties where money settles.

    The actor settling or allocating must differ from everyone who
    created, inspected or checked the thing being settled; a blank
    ``others`` entry (not yet recorded) constrains nobody.
    """
    cleaned = actor.strip()
    for other in others:
        if other and cleaned == other.strip():
            raise ConflictError(f"segregation of duties: {cleaned} cannot {what} their own work")
