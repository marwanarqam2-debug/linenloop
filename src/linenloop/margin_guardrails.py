"""Margin guardrails: approval bands, discount authority, exceptions.

Three tables, one decision. Margin bands say which role must approve a
quote at a given margin; the discount authority matrix says how much
discount each role may give, up to what value, and never below what
margin. A quote request snapshots its band, required role and whether
it is an exception -- discount beyond the requester's authority, margin
below their floor, value beyond their limit, or a band that demands a
second pair of eyes. Exceptions need two approvers, neither of them
the requester and not the same person twice. Standard quotes still
need one approver who is not the requester: self-approval is not
approval, whatever the margin.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.records import insert_coded, list_coded
from linenloop.tenders_common import (
    fetch_coded,
    new_coded,
    require_role,
)

SUBJECT_KINDS = ("tender", "contract", "rate_card", "quote")
QUOTE_STATUSES = ("pending", "awaiting_second", "approved", "rejected")
_SELECT = (
    "SELECT q.*, cu.code AS customer_code FROM quote_approvals q"
    " LEFT JOIN customers cu ON cu.id = q.customer_id WHERE q.code = ?"
)


@mutation
def add_margin_band(
    db: Database,
    actor: str,
    code: str,
    name: str,
    min_margin_bps: int,
    max_margin_bps: int,
    approver_role: str,
    max_discount_bps: int = 0,
    requires_second: bool = False,
) -> Row:
    """Add an approval band; active bands may not overlap."""
    code = new_coded(db, "margin_bands", code, "margin band", "band code")
    v.require_int(min_margin_bps, "minimum margin basis points", -10000, 10000)
    v.require_int(max_margin_bps, "maximum margin basis points", -10000, 10000)
    if max_margin_bps < min_margin_bps:
        raise StateError("band maximum margin must not be below its minimum")
    v.require_int(max_discount_bps, "maximum discount basis points", 0, 10000)
    overlap = db.query_one(
        "SELECT code FROM margin_bands WHERE status = 'active'"
        " AND min_margin_bps <= ? AND max_margin_bps >= ?",
        (max_margin_bps, min_margin_bps),
    )
    if overlap:
        raise ConflictError(f"margin band overlaps active band {overlap['code']}")
    insert_coded(
        db,
        actor,
        "margin_bands",
        "margin_band",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "min_margin_bps": min_margin_bps,
            "max_margin_bps": max_margin_bps,
            "approver_role": require_role(approver_role, "approver role"),
            "max_discount_bps": max_discount_bps,
            "requires_second": 1 if requires_second else 0,
            "created_at": utc_now(),
        },
        None,
        action="margin.band_add",
    )
    return get_margin_band(db, code)


def get_margin_band(db: Database, code: str) -> Row:
    return fetch_coded(
        db, "SELECT * FROM margin_bands WHERE code = ?", code, "margin band", "band code"
    )


def list_margin_bands(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ("active", "retired"), "status")
    return list_coded(db, "margin_bands", limit, ("status", status))


@mutation
def retire_margin_band(db: Database, actor: str, code: str) -> Row:
    band = get_margin_band(db, code)
    if band["status"] == "retired":
        raise StateError(f"margin band {code} is already retired")
    db.execute("UPDATE margin_bands SET status = 'retired' WHERE id = ?", (band["id"],))
    db.audit(actor, "margin.band_retire", "margin_band", int(band["id"]), {"code": code})
    return get_margin_band(db, code)


def band_for_margin(db: Database, margin: int) -> Row | None:
    """The active band containing a margin, or None if unbanded."""
    return db.query_one(
        "SELECT * FROM margin_bands WHERE status = 'active'"
        " AND min_margin_bps <= ? AND max_margin_bps >= ? ORDER BY min_margin_bps",
        (margin, margin),
    )


@mutation
def set_discount_authority(
    db: Database,
    actor: str,
    role: str,
    max_discount_bps: int,
    max_value_cents: int = 0,
    min_margin_bps: int = 0,
) -> Row:
    """Set one row of the authority matrix (0 value means unlimited)."""
    role = require_role(role)
    v.require_int(max_discount_bps, "maximum discount basis points", 0, 10000)
    v.require_int(max_value_cents, "maximum value", minimum=0)
    v.require_int(min_margin_bps, "minimum margin basis points", -10000, 10000)
    db.execute(
        "INSERT INTO discount_authorities (role, max_discount_bps, max_value_cents,"
        " min_margin_bps, created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(role) DO UPDATE SET max_discount_bps = excluded.max_discount_bps,"
        " max_value_cents = excluded.max_value_cents,"
        " min_margin_bps = excluded.min_margin_bps",
        (role, max_discount_bps, max_value_cents, min_margin_bps, utc_now()),
    )
    db.audit(
        actor,
        "margin.authority_set",
        "discount_authority",
        None,
        {"role": role, "max_discount_bps": max_discount_bps},
    )
    return get_discount_authority(db, role)


def get_discount_authority(db: Database, role: str) -> Row:
    role = require_role(role)
    row = db.query_one("SELECT * FROM discount_authorities WHERE role = ?", (role,))
    if row is None:
        raise NotFoundError(f"no discount authority set for role {role}")
    return row


def list_discount_authorities(db: Database) -> list[Row]:
    return db.query(
        "SELECT role, max_discount_bps, max_value_cents, min_margin_bps"
        " FROM discount_authorities ORDER BY role"
    )
