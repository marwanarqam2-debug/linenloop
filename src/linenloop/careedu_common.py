"""Shared plumbing for the care & education vertical.

People here are synthetic codes only -- a resident or student is a
code, a room/house code and a billing split, never a name or other
personal data. Money is USD integer cents; counts, grams and basis
points are strict integers (bools and floats are refused at the
boundary, because ``True`` is not one credit and ``1.5`` is not a
price). Rounding delegates to :mod:`linenloop.arithmetic` so the
half-away-from-zero rule lives in exactly one place.

Safeguarding note, stated plainly: actors, witnesses and collector
references are *attribution*, not authentication. Nothing here proves
who stood at the counter; it records who the operator said stood
there, in an append-only audit trail an investigator can follow.
"""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, ceil_div, ratio_bps, require_bps
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.money import MAX_CENTS
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    insert_audited,
    record_status_change,
)

__all__ = [
    "SEGREGATIONS",
    "bps_amount",
    "ceil_div",
    "fetch_coded",
    "fetch_institution",
    "fetch_person",
    "insert_coded",
    "insert_row",
    "pickup_hash",
    "ratio_bps",
    "require_active",
    "require_bps",
    "require_cents",
    "require_flag",
    "require_strict_int",
    "row_by_id",
    "set_coded_status",
    "split_amount",
]

# Infection-aware segregation streams. ``infectious`` is the stream
# that must never be mixed down into a lesser one (see collections).
SEGREGATIONS = ("standard", "delicate", "infectious")
SEGREGATION_RANK = {"standard": 0, "delicate": 1, "infectious": 2}


def require_strict_int(
    value: int, field: str, minimum: int | None = None, maximum: int | None = None
) -> int:
    """An int that is really an int: bool/float/str are refused, not coerced."""
    return v.require_strict_int(value, field, minimum, maximum, noun="integer")


def require_cents(value: int, field: str, minimum: int | None = None) -> int:
    """Strict integer cents within the ledger bound; no silent default."""
    cents = v.require_cents_amount(value, field, minimum, MAX_CENTS)
    if cents < -MAX_CENTS:
        raise ValidationError(f"{field} is unreasonably large: {value}")
    return cents


def require_flag(value: int, field: str) -> int:
    """An explicit 0/1 flag; anything else is refused, never truthiness."""
    return require_strict_int(value, field, 0, 1)


def split_amount(amount_cents: int, person_bps: int) -> tuple[int, int]:
    """Split a charge person/institution so the shares sum to the total.

    The person share rounds half away from zero once; the institution
    takes the remainder, so no cent is created or destroyed.
    """
    require_cents(amount_cents, "amount", minimum=0)
    require_bps(person_bps, "person split basis points")
    person = bps_amount(amount_cents, person_bps)
    return person, amount_cents - person


def pickup_hash(pickup_code: str) -> str:
    """SHA-256 of a locker pickup code; the code itself is never stored."""
    cleaned = v.require_text(pickup_code, "pickup code", 64)
    if len(cleaned) < 4:
        raise ValidationError("pickup code must be at least 4 characters")
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


_CAREEDU_TABLES = frozenset(
    {
        "careedu_access_log",
        "careedu_bags",
        "careedu_charges",
        "careedu_collection_items",
        "careedu_collections",
        "careedu_collectors",
        "careedu_credit_ledger",
        "careedu_demand_profiles",
        "careedu_drops",
        "careedu_garments",
        "careedu_handovers",
        "careedu_houses",
        "careedu_institutions",
        "careedu_lockers",
        "careedu_lost_property",
        "careedu_par_levels",
        "careedu_people",
        "careedu_plans",
        "careedu_segregation_rules",
        "careedu_subscriptions",
        "careedu_terms",
    }
)


def insert_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    action: str,
    values: dict[str, Any],
    detail: dict[str, Any] | None = None,
) -> int:
    """Insert one care-education row and audit it (shared write shape)."""
    return insert_audited(
        db, actor, table, entity, action, values, detail or {}, allowed=_CAREEDU_TABLES
    )


def insert_coded(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    code: str,
    values: dict[str, Any],
) -> int:
    """Insert a coded entity: refuse a duplicate code, stamp, audit ``<entity>.add``."""
    ensure_new_code(db, table, code, entity.replace("_", " "))
    row = {"code": code, **values, "created_by": actor, "created_at": utc_now()}
    return insert_row(db, actor, table, entity, f"{entity}.add", row, {"code": code})


def fetch_coded(db: Database, table: str, code: str, label: str, select: str = "") -> Row:
    """Fetch one coded row; ``select`` is a full by-code query with one ``?``."""
    sql = select or f"SELECT * FROM {table} WHERE code = ?"  # noqa: S608
    return fetch_by_code(db, sql, code, label)


def fetch_institution(db: Database, code: str) -> Row:
    return fetch_coded(db, "careedu_institutions", code, "institution")


def fetch_person(db: Database, code: str) -> Row:
    return fetch_coded(db, "careedu_people", code, "person")


def require_active(row: Row, label: str, code: str) -> None:
    if str(row["status"]) != "active":
        raise ConflictError(f"{label} {code} is {row['status']}, not active")


def set_coded_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    code: str,
    status: str,
    statuses: tuple[str, ...],
    transitions: dict[str, tuple[str, ...]],
    *,
    extra: dict[str, Any] | None = None,
) -> Row:
    """Validate and apply a coded entity's status move, audited once here.

    Entity-specific guards run in the caller before this, in that
    order; ``extra`` carries dated stamps (``left_on`` and friends)
    applied in the same transaction as the status update.
    """
    status = v.require_choice(status, statuses, "status")
    row = fetch_coded(db, table, code, entity.replace("_", " "))
    check_transition(str(row["status"]), status, transitions, entity.replace("_", " "), code)
    if extra:
        assignments = ", ".join(f"{name} = ?" for name in extra)
        if not all(name.isidentifier() for name in extra):
            raise StateError("status extra columns are not plain identifiers")
        db.execute(
            f"UPDATE {table} SET {assignments} WHERE id = ?",  # noqa: S608
            (*extra.values(), row["id"]),
        )
    record_status_change(db, actor, table, entity, code, row, status)
    return fetch_coded(db, table, code, entity.replace("_", " "))


def date_range(starts_on: str, ends_on: str, label: str = "period") -> tuple[date, date]:
    start = v.parse_date(starts_on, f"{label} start")
    end = v.parse_date(ends_on, f"{label} end")
    if end < start:
        raise ValidationError(f"{label} end must not be before its start")
    return start, end


def row_by_id(db: Database, table: str, row_id: int) -> Row:
    """Fetch a just-inserted row by id; absence is a broken invariant."""
    if not table.isidentifier():
        raise StateError(f"table {table!r} is not a plain identifier")
    row = db.query_one(f"SELECT * FROM {table} WHERE id = ?", (row_id,))  # noqa: S608
    if row is None:
        raise StateError(f"{table} row {row_id} vanished after insert")
    return row
