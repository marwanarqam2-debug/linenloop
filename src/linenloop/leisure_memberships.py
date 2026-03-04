"""Membership tiers and memberships: who may take a towel.

A tier belongs to a chain and prices the towel allowance it
includes; a membership joins one member reference to one site
on one tier of that site's chain -- a tier from another chain
is refused, because its allowance was never sold there. The fee
is snapshotted onto the membership so a later tier repricing
never rewrites what a member agreed. Active memberships may
not pass site capacity, and one member reference holds at most
one live membership per site. Freezing pauses the membership
without freeing the capacity it will return to.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    ratio_bps,
    reference_code,
    require_cents,
    require_count,
    stamp,
)
from linenloop.leisure_gyms import get_site, require_active_chain, require_active_site
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, sum_query

TIER_STATUSES = ("active", "retired")
MEMBERSHIP_STATUSES = ("active", "frozen", "cancelled", "expired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("frozen", "cancelled", "expired"),
    "frozen": ("active", "cancelled", "expired"),
    "cancelled": (),
    "expired": (),
}

_TIER_SELECT = (
    "SELECT x.*, ch.code AS chain_code FROM leisure_membership_tiers x"
    " JOIN leisure_gym_chains ch ON ch.id = x.chain_id"
)
_MEMBER_SELECT = (
    "SELECT x.*, s.code AS site_code, t.code AS tier_code,"
    " t.towel_allowance AS towel_allowance"
    " FROM leisure_memberships x"
    " JOIN leisure_gym_sites s ON s.id = x.site_id"
    " JOIN leisure_membership_tiers t ON t.id = x.tier_id"
)


@mutation
def add_tier(
    db: Database,
    actor: str,
    code: str,
    chain_code: str,
    name: str,
    monthly_fee_cents: int,
    towel_allowance: int = 0,
    guest_passes: int = 0,
    freeze_days: int = 0,
) -> Row:
    code = v.require_code(code, "membership tier code")
    chain = require_active_chain(db, chain_code)
    tier_name = v.require_text(name, "tier name")
    clash = db.query_one(
        "SELECT code FROM leisure_membership_tiers WHERE chain_id = ? AND LOWER(name) = LOWER(?)",
        (chain["id"], tier_name),
    )
    if clash:
        raise ConflictError(
            f"chain {chain_code} already has a tier named {tier_name} ({clash['code']})"
        )
    create_coded(
        db,
        actor,
        "leisure_membership_tiers",
        "leisure_membership_tier",
        "membership tier",
        {
            "code": code,
            "chain_id": int(chain["id"]),
            "name": tier_name,
            "monthly_fee_cents": require_cents(monthly_fee_cents, "monthly fee cents"),
            "towel_allowance": require_count(towel_allowance, "towel allowance"),
            "guest_passes": require_count(guest_passes, "guest passes"),
            "freeze_days": require_count(freeze_days, "freeze days", 0, 366),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_tier(db, code)


def get_tier(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _TIER_SELECT, code, "membership tier")
    row["active_members"] = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM leisure_memberships WHERE tier_id = ? AND status = 'active'",
        (row["id"],),
    )
    return row


def list_tiers(db: Database, chain_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_select(
        db, _TIER_SELECT, "x.monthly_fee_cents, x.code", limit, ("ch.code", chain_code or None)
    )


@mutation
def add_membership(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    tier_code: str,
    member_ref: str,
    started_on: str,
    ends_on: str = "",
) -> Row:
    code = v.require_code(code, "membership code")
    member = reference_code(member_ref, "member reference")
    started = v.parse_date(started_on, "membership start")
    ends = v.parse_date(ends_on, "membership end") if ends_on else None
    if ends is not None and ends < started:
        raise ValidationError("membership end precedes its start")
    site = require_active_site(db, site_code)
    tier = get_tier(db, tier_code)
    if tier["status"] != "active":
        raise StateError(f"tier {tier_code} is {tier['status']}; it sells no memberships")
    if int(tier["chain_id"]) != int(site["chain_id"]):
        raise ValidationError(
            f"tier {tier_code} belongs to chain {tier['chain_code']},"
            f" not site {site_code}'s chain {site['chain_code']}"
        )
    live = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM leisure_memberships"
        " WHERE site_id = ? AND member_ref = ? AND status IN ('active', 'frozen')",
        (site["id"], member),
    )
    if live:
        raise ConflictError(f"member {member} already holds a live membership at {site_code}")
    held = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM leisure_memberships"
        " WHERE site_id = ? AND status IN ('active', 'frozen')",
        (site["id"],),
    )
    if held >= int(site["member_capacity"]):
        raise ConflictError(
            f"site {site_code} is full: {held} live memberships"
            f" against capacity {site['member_capacity']}"
        )
    create_coded(
        db,
        actor,
        "leisure_memberships",
        "leisure_membership",
        "membership",
        {
            "code": code,
            "site_id": int(site["id"]),
            "tier_id": int(tier["id"]),
            "member_ref": member,
            "started_on": started.isoformat(),
            "ends_on": ends.isoformat() if ends else "",
            "monthly_fee_cents": int(tier["monthly_fee_cents"]),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_membership(db, code)


def get_membership(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _MEMBER_SELECT, code, "membership")


def list_memberships(
    db: Database,
    site_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, MEMBERSHIP_STATUSES)
    return list_select(
        db,
        _MEMBER_SELECT,
        "x.started_on, x.code",
        limit,
        ("s.code", site_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_membership_status(db: Database, actor: str, code: str, status: str) -> Row:
    membership = get_membership(db, code)
    move_status(
        db,
        actor,
        "leisure_memberships",
        "leisure_membership",
        "membership",
        membership,
        status,
        _TRANSITIONS,
    )
    return get_membership(db, code)


def tier_mix(db: Database, site_code: str) -> list[Row]:
    """Live memberships at a site by tier, shares summing by row.

    Shares are each tier's basis points of the site's live
    memberships, rounded once per row for reading; the counts
    beneath them are exact.
    """
    site = get_site(db, site_code)
    rows = db.query(
        "SELECT t.code AS tier_code, t.name AS tier_name, COUNT(*) AS members,"
        " COALESCE(SUM(x.monthly_fee_cents), 0) AS monthly_fee_cents,"
        " COALESCE(SUM(t.towel_allowance), 0) AS towel_allowance"
        " FROM leisure_memberships x"
        " JOIN leisure_membership_tiers t ON t.id = x.tier_id"
        " WHERE x.site_id = ? AND x.status IN ('active', 'frozen')"
        " GROUP BY t.code, t.name ORDER BY members DESC, t.code",
        (site["id"],),
    )
    total = sum(int(row["members"]) for row in rows)
    for row in rows:
        row["share_bps"] = ratio_bps(int(row["members"]), total)
    return rows
