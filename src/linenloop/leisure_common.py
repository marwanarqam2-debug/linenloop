"""Shared plumbing for the leisure & sport round.

Stadiums, gyms and spas buy linen by the event, the member and
the treatment, so this round's quantities are people (capacity,
attendance, members), pieces (towels issued, returned, lost),
minutes (turnaround) and integer USD cents; ratios are basis
points. Floats and bools are refused at the boundary, exactly as
elsewhere, and every division that reaches storage goes through
the exact helpers re-exported here -- a demand forecast, a loss
rate and a charge split are recomputed identically on any
machine. Holder and member references are coded strings validated
here; no personal data is held. Splits that must sum to a total
(a charge pool across venues) use largest-remainder
apportionment via :func:`linenloop.tenders_common.allocate_exact`,
so no cent and no basis point is created or lost. Segregation of
duties is one helper: whoever drafted a charge run or a peak
plan is never who finalises or approves it.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_share, ceil_div, ratio_bps, round_div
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
    "bps_share",
    "ceil_div",
    "create_row",
    "fetch_coded",
    "insert_child_row",
    "list_rows",
    "moment",
    "parse_pairs",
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
    {
        "leisure_venue_zones",
        "leisure_exchange_points",
        "leisure_charge_lines",
        "leisure_pass_admissions",
        "leisure_peak_days",
    }
)
MAX_CENTS = 10**12

require_cents = cents_checker(MAX_CENTS, 0)
# People and pieces: a stadium crowd or a day's towels fits well
# inside a million; the cap keeps products inside int64.
require_count = count_checker(0, 1_000_000)
require_bps = bps_checker(BPS_WHOLE)


def reference_code(value: str, field: str) -> str:
    """An external reference (member, holder, zone) as a coded string."""
    return v.require_code(value, field)


def moment(value: str, field: str) -> tuple[datetime, str]:
    """A validated operator moment and its stored text form."""
    parsed = v.naive_utc(v.parse_moment(value, field))
    return parsed, v.moment_text(parsed)


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the approver is never the originator."""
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
