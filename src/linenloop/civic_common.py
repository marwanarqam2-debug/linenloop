"""Shared plumbing for the civic round (public sector laundry).

Money is integer USD cents and every ratio, score and weight is
basis points; floats and bools are refused at the boundary, exactly
as elsewhere. Authorities, landlords, properties, tenancies,
bidders and document references are coded strings validated here --
these tables are deliberately self-contained, so a call-off, a void
or a disclosure pack names its authority and property the way a
council report would, without a foreign key into the operational
records and without holding any personal data. Splits that must sum
to a total (a budget year apportioned across categories) use
largest-remainder apportionment via
:func:`linenloop.tenders_common.allocate_exact`, so no cent and no
basis point is created or lost. Segregation of duties is one
helper: the person who created, recorded or issued a thing is never
the person who awards, credits, releases or writes it off.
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
    stamp,
)
from linenloop.tenders_common import allocate_exact, parse_pairs
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "allocate_exact",
    "audit",
    "authority_code",
    "bps_share",
    "create_row",
    "fetch_coded",
    "insert_child_row",
    "list_rows",
    "parse_pairs",
    "property_code",
    "ratio_bps",
    "reference_code",
    "require_bps",
    "require_cents",
    "require_count",
    "require_second_person",
    "round_div",
    "stamp",
]

CHILD_TABLES = frozenset(
    {"civic_calloff_lines", "civic_disclosure_items", "civic_budget_allocations"}
)
MAX_CENTS = 10**12

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def authority_code(value: str) -> str:
    """A council/authority reference as a coded string, in domain."""
    return v.require_code(value, "authority code")


def property_code(value: str) -> str:
    """A property reference as a coded string, validated in domain."""
    return v.require_code(value, "property code")


def reference_code(value: str, field: str) -> str:
    """Any other external reference (tenancy, bidder, document)."""
    return v.require_code(value, field)


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the decider is never the originator."""
    if actor.strip().lower() == other.strip().lower():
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
    return create_coded(db, actor, table, entity, label, values, detail)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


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
