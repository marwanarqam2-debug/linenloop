"""Shared plumbing for the factory round (automotive & manufacturing).

Money is integer USD cents, ratios basis points, ESD resistance
exact integer ohms and paint-shop particle counts exact integers;
floats and bools are refused at the boundary, exactly as
elsewhere. Workers are coded references only -- no names or
personal data are held -- and a worker's role, line and shift are
what tie a garment issue, a locker and a charge line back to the
plant that pays for them. Splits that must sum to a total (a
shared service pool apportioned across lines and shifts) use
largest-remainder apportionment via
:func:`linenloop.tenders_common.allocate_exact`, so no cent is
created or lost. Segregation of duties is one helper: whoever
recorded a wash batch, raised a repair or drafted a charge run
is never who validates, approves or finalises it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_share, ratio_bps, round_div, round_fraction
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError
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
    "CONTAMINATION_CLASSES",
    "PAINT_PARTICLE_LIMITS",
    "allocate_exact",
    "audit",
    "bps_share",
    "create_row",
    "fetch_coded",
    "grade_for_bps",
    "insert_child_row",
    "list_rows",
    "parse_particles",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_ohms",
    "require_second_person",
    "role_code",
    "round_div",
    "round_fraction",
    "stamp",
    "worker_code",
]

CHILD_TABLES = frozenset(
    {
        "factory_programme_items",
        "factory_changeovers",
        "factory_paint_readings",
        "factory_charge_lines",
        "factory_audit_sections",
    }
)
MAX_CENTS = 10**12
# ESD garment resistance is measured in whole ohms; the dissipative
# window runs from 10^5 to 10^9 ohms in practice, and the bound
# keeps a mis-keyed reading from entering as a plausible value.
MAX_OHMS = 10**12

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)

# Paint-shop contamination classes and the lint/particle ceiling a
# washed batch of that class must stay at or under, per reading.
# Class 1 is the final-coat booth: lint-free garments, tightest cap.
CONTAMINATION_CLASSES = ("none", "class_3", "class_2", "class_1")
PAINT_PARTICLE_LIMITS = {"class_3": 2000, "class_2": 500, "class_1": 100}


def require_ohms(value: int, field: str, minimum: int = 1) -> int:
    """A strict integer resistance in ohms; no float ever enters."""
    return v.require_strict_int(value, field, minimum, MAX_OHMS, noun="integer ohms")


def worker_code(value: str) -> str:
    """A worker reference as a coded string, validated in domain."""
    return v.require_code(value, "worker code")


def role_code(value: str) -> str:
    """A job-role reference as a coded string, validated in domain."""
    return v.require_code(value, "role code")


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the approver is never the originator."""
    if actor.strip().lower() == other.strip().lower():
        raise ConflictError(f"{what} needs a second person; {actor} originated it")


def parse_particles(text: str, field: str = "particles") -> list[int]:
    """Comma-separated particle counts from the command line."""
    counts: list[int] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            raise ValidationError(f"{field} must be comma-separated particle counts")
        try:
            value = int(token)
        except ValueError:
            raise ValidationError(
                f"{field} must be comma-separated particle counts: {token!r}"
            ) from None
        counts.append(require_count(value, field))
    if not counts:
        raise ValidationError(f"{field} must name at least one reading")
    return counts


def grade_for_bps(score_bps: int) -> str:
    """Compliance audit grade bands, shared by audits and reports."""
    if score_bps >= 9000:
        return "A"
    if score_bps >= 8000:
        return "B"
    if score_bps >= 7000:
        return "C"
    return "D"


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
