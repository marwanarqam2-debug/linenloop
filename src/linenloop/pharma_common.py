"""Shared plumbing for the pharma and cleanroom round.

Quantities are integers everywhere: particle and microbial limits
are whole counts, dose is deci-kGy (250 is 25.0 kGy), endotoxin and
bioburden results are whole scaled units against a whole limit, and
money is integer USD cents. Floats and bools are refused at every
boundary by the shared checkers. Segregation of duties is one helper
here -- a second person, compared case-insensitively -- so release,
OOS closure, protocol approval and CAPA verification cannot drift
into four slightly different rules. People appear only as synthetic
operator/assessor/lab/owner codes.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import bps_share, ratio_bps, round_fraction
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError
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
    row_by_id,
    stamp,
)

__all__ = [
    "CHILD_TABLES",
    "CODED_TABLES",
    "GRADE_SYSTEMS",
    "TEST_KINDS",
    "audit_row",
    "bps_share",
    "create_row",
    "customer_row",
    "fetch_coded",
    "insert_audited_child",
    "insert_child_row",
    "item_row",
    "list_rows",
    "move_row_status",
    "ratio_bps",
    "require_active_row",
    "require_bps",
    "require_cents",
    "require_count",
    "require_dose",
    "require_second_person",
    "resolve_plant",
    "round_fraction",
    "row_by_id",
    "stamp",
]

GRADE_SYSTEMS = ("eu_gmp", "iso14644")
TEST_KINDS = ("bioburden", "endotoxin", "particle", "sterility", "microbial")

CODED_TABLES = frozenset(
    {
        "pharma_cleanroom_grades",
        "pharma_programmes",
        "pharma_gowning_qualifications",
        "pharma_sterilisation_batches",
        "pharma_test_results",
        "pharma_capa_actions",
        "pharma_oos_investigations",
        "pharma_validation_protocols",
        "pharma_deviations",
    }
)
CHILD_TABLES = frozenset(
    {
        "pharma_programme_garments",
        "pharma_gowning_attempts",
        "pharma_dose_records",
        "pharma_validation_steps",
    }
)

MAX_CENTS = 10**12
MAX_DOSE_DECI_KGY = 10_000

require_cents = v.cents_checker(MAX_CENTS, 0)
require_count = v.count_checker(0, 10_000_000, noun="whole count")
require_bps = v.bps_checker(10_000, noun="whole basis points")


def require_dose(value: int, field: str, minimum: int = 0) -> int:
    """Dose in deci-kGy; fractional kGy never enters as a float."""
    return v.require_strict_int(value, field, minimum, MAX_DOSE_DECI_KGY, noun="deci-kGy")


def customer_row(db: Database, customer_code: str) -> Row:
    return get_customer(db, customer_code)


def item_row(db: Database, item_code: str) -> Row:
    return get_item(db, item_code)


def resolve_plant(db: Database, plant_code: str, *, active: bool = False) -> Row:
    return require_active_plant(db, plant_code) if active else get_plant(db, plant_code)


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_coded_row(db, select, code, label)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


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


insert_child_row = child_inserter(CHILD_TABLES)


def insert_audited_child(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    action: str,
    parent_id: int,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    """Child row that is itself evidence (attempt, dose, step result).

    Audited against the parent entity, so a parent's audit trail
    gathers its evidence chain in one query.
    """
    row_id = insert_child_row(db, table, values)
    audit_row(db, actor, action, entity, parent_id, detail or {})
    return row_id


def move_row_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    status: str,
    transitions: dict[str, tuple[str, ...]],
    extra: Mapping[str, object] | None = None,
    detail: dict[str, object] | None = None,
) -> None:
    move_status(
        db,
        actor,
        table,
        entity,
        label,
        row,
        status,
        transitions,
        detail=detail,
        extra=extra,
        allowed=CODED_TABLES,
    )


def require_second_person(actor: str, first: str, what: str) -> None:
    """Segregation of duties: ``actor`` must differ from ``first``."""
    if first and actor.strip().lower() == first.strip().lower():
        raise ConflictError(
            f"segregation of duties: {what} must be done by a second person;"
            f" {first} already acted on this record"
        )


def effective_range(effective_from: str, effective_to: str | None) -> tuple[date, date | None]:
    start = v.parse_date(effective_from, "effective from")
    end = v.parse_date(effective_to, "effective to") if effective_to else None
    if end is not None and end < start:
        raise ValidationError("effective to must not be before effective from")
    return start, end


def row_date(row: Row, column: str) -> date | None:
    value: Any = row.get(column)
    return date.fromisoformat(str(value)) if value else None
