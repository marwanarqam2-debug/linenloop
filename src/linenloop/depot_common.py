"""Shared plumbing for the depot round (transport and warehousing).

Money is integer USD cents and every ratio is basis points; floats
and bools are refused at the boundary, exactly as elsewhere.
Temperatures are deci-degrees Celsius (-250 is -25.0 C) and thermal
insulation is milli-clo (2500 is 2.5 clo), so cold-chain ratings
stay integer too. Workers, agencies and garments are coded strings
validated here -- these tables are deliberately self-contained, so
an issue names its wearer and its agency the way a depot notice
board would, without a foreign key into the people records. Splits
that must sum to a total (a period charge across depots) use
largest-remainder apportionment via
:func:`linenloop.tenders_common.allocate_exact`, so no cent and no
basis point is created or lost. Segregation of duties is one
helper: the person who created, issued or requested a thing is
never the person who inspects, confirms, finalises or waives it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_share, ratio_bps, round_div
from linenloop.db import Database, Row
from linenloop.errors import ConflictError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)
from linenloop.tenders_common import allocate_exact
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "CODED_TABLES",
    "ROLE_KINDS",
    "agency_code",
    "allocate_exact",
    "audit",
    "bps_share",
    "create_row",
    "fetch_coded",
    "garment_code",
    "insert_child_row",
    "list_rows",
    "move_row_status",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_second_person",
    "round_div",
    "stamp",
    "worker_code",
]

ROLE_KINDS = ("driver", "warehouse", "supervisor", "shunter", "office")

CODED_TABLES = frozenset(
    {
        "depot_sites",
        "depot_shift_patterns",
        "depot_uniform_programmes",
        "depot_uniform_issues",
        "depot_cold_programmes",
        "depot_cold_rotations",
        "depot_cold_inspections",
        "depot_agency_kits",
        "depot_agency_issues",
        "depot_welfare_services",
        "depot_welfare_counts",
        "depot_peak_plans",
        "depot_charge_runs",
    }
)
CHILD_TABLES = frozenset(
    {
        "depot_uniform_lines",
        "depot_cold_garments",
        "depot_agency_kit_lines",
        "depot_peak_lines",
        "depot_charge_lines",
    }
)
MAX_CENTS = 10**12

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def worker_code(value: str) -> str:
    """A wearer reference as a coded string, validated in domain."""
    return v.require_code(value, "worker code")


def agency_code(value: str) -> str:
    """An agency reference as a coded string, validated in domain."""
    return v.require_code(value, "agency code")


def garment_code(value: str) -> str:
    """A garment reference as a coded string, validated in domain."""
    return v.require_code(value, "garment code")


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the decider is never the originator."""
    if other and actor.strip().lower() == other.strip().lower():
        raise ConflictError(f"{what} needs a second person; {actor} originated it")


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
    return create_coded(db, actor, table, entity, label, values, detail, allowed=CODED_TABLES)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


def move_row_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    status: str,
    transitions: dict[str, tuple[str, ...]],
    detail: dict[str, object] | None = None,
    extra: Mapping[str, object] | None = None,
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


insert_child_row = child_inserter(CHILD_TABLES)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, Any],
) -> None:
    audit_row(db, actor, action, entity, row_id, detail)
