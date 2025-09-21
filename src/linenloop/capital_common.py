"""Shared plumbing for the capital round (finance III).

Money is integer USD cents and every ratio is basis points; floats
and bools are refused at the boundary, exactly as elsewhere.
Customer and invoice references are coded strings validated here --
these tables are deliberately self-contained, so a claim, a factored
receivable or an investor pack line names its customer and invoice
the way an external report would, without a foreign key into the
operational records. Splits that must sum to a total (a factor
batch's advance and fee across its lines, concentration shares
across customers) use largest-remainder apportionment via
:func:`linenloop.tenders_common.allocate_exact`, so no cent and no
basis point is created or lost. Segregation of duties is one
helper: the person who filed, funded or requested a thing is never
the person who decides, settles or waives it.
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
from linenloop.tenders_common import allocate_exact
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "allocate_exact",
    "audit",
    "bps_share",
    "create_row",
    "customer_code",
    "fetch_coded",
    "insert_child_row",
    "invoice_code",
    "list_rows",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_ratio_bps",
    "require_second_person",
    "round_div",
    "stamp",
]

CHILD_TABLES = frozenset({"capital_factor_lines", "capital_pack_lines", "capital_pack_customers"})
MAX_CENTS = 10**12
# A covenant ratio may run to 100x (leverage headroom is stated in
# the same unit as interest cover), so its cap is not 10000.
MAX_RATIO_BPS = 1_000_000

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)
require_ratio_bps = bps_checker(MAX_RATIO_BPS)


def customer_code(value: str) -> str:
    """A customer reference as a coded string, validated in domain."""
    return v.require_code(value, "customer code")


def invoice_code(value: str) -> str:
    """An invoice reference as a coded string, validated in domain."""
    return v.require_code(value, "invoice code")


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
