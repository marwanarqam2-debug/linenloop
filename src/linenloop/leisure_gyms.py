"""Gym chains and sites: the estate a towel programme serves.

A chain owns sites and membership tiers; a site carries the
member capacity its changing rooms and towel points can serve.
Site reports count live memberships and their monthly fees from
the membership rows, never from a typed total, so utilisation
and revenue always reconcile to who actually holds a membership.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.leisure_common import (
    ratio_bps,
    require_count,
    stamp,
)
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

CHAIN_STATUSES = ("active", "closed")
SITE_STATUSES = ("active", "refurbishment", "closed")
_SITE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("refurbishment", "closed"),
    "refurbishment": ("active", "closed"),
    "closed": (),
}

_CHAIN_SELECT = "SELECT x.* FROM leisure_gym_chains x"
_SITE_SELECT = (
    "SELECT x.*, ch.code AS chain_code FROM leisure_gym_sites x"
    " JOIN leisure_gym_chains ch ON ch.id = x.chain_id"
)


@mutation
def add_chain(db: Database, actor: str, code: str, name: str, region: str = "") -> Row:
    code = v.require_code(code, "gym chain code")
    create_coded(
        db,
        actor,
        "leisure_gym_chains",
        "leisure_gym_chain",
        "gym chain",
        {
            "code": code,
            "name": v.require_text(name, "chain name"),
            "region": v.optional_text(region, "region"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_chain(db, code)


def get_chain(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _CHAIN_SELECT, code, "gym chain")
    totals = db.query_one(
        "SELECT COUNT(*) AS sites,"
        " COALESCE(SUM(member_capacity), 0) AS member_capacity"
        " FROM leisure_gym_sites WHERE chain_id = ? AND status = 'active'",
        (row["id"],),
    )
    row["active_sites"] = int(totals["sites"]) if totals else 0
    row["member_capacity"] = int(totals["member_capacity"]) if totals else 0
    return row


def require_active_chain(db: Database, code: str) -> Row:
    chain = get_chain(db, code)
    if chain["status"] != "active":
        raise StateError(f"gym chain {code} is {chain['status']}; it takes no new work")
    return chain


@mutation
def add_site(
    db: Database,
    actor: str,
    code: str,
    chain_code: str,
    name: str,
    member_capacity: int,
    city: str = "",
    towel_points: int = 0,
) -> Row:
    code = v.require_code(code, "gym site code")
    chain = require_active_chain(db, chain_code)
    create_coded(
        db,
        actor,
        "leisure_gym_sites",
        "leisure_gym_site",
        "gym site",
        {
            "code": code,
            "chain_id": int(chain["id"]),
            "name": v.require_text(name, "site name"),
            "city": v.optional_text(city, "city"),
            "member_capacity": require_count(member_capacity, "member capacity", 1),
            "towel_points": require_count(towel_points, "towel points"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_site(db, code)


def _with_members(db: Database, row: Row) -> Row:
    totals = db.query_one(
        "SELECT COUNT(*) AS members,"
        " COALESCE(SUM(monthly_fee_cents), 0) AS fees"
        " FROM leisure_memberships WHERE site_id = ? AND status = 'active'",
        (row["id"],),
    )
    members = int(totals["members"]) if totals else 0
    row["active_members"] = members
    row["monthly_fee_cents"] = int(totals["fees"]) if totals else 0
    row["utilisation_bps"] = ratio_bps(members, int(row["member_capacity"]))
    return row


def get_site(db: Database, code: str) -> Row:
    return _with_members(db, fetch_coded_row(db, _SITE_SELECT, code, "gym site"))


def list_sites(
    db: Database,
    chain_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SITE_STATUSES)
    rows = list_select(
        db,
        _SITE_SELECT,
        "x.code",
        limit,
        ("ch.code", chain_code or None),
        ("x.status", cleaned),
    )
    # One aggregate for the whole page, not a query per site.
    totals = {
        int(row["site_id"]): row
        for row in db.query(
            "SELECT site_id, COUNT(*) AS members,"
            " COALESCE(SUM(monthly_fee_cents), 0) AS fees"
            " FROM leisure_memberships WHERE status = 'active' GROUP BY site_id"
        )
    }
    for row in rows:
        found = totals.get(int(row["id"]))
        members = int(found["members"]) if found else 0
        row["active_members"] = members
        row["monthly_fee_cents"] = int(found["fees"]) if found else 0
        row["utilisation_bps"] = ratio_bps(members, int(row["member_capacity"]))
    return rows


def require_active_site(db: Database, code: str) -> Row:
    site = get_site(db, code)
    if site["status"] != "active":
        raise StateError(f"gym site {code} is {site['status']}; only an active site takes work")
    return site


@mutation
def set_site_status(db: Database, actor: str, code: str, status: str) -> Row:
    site = get_site(db, code)
    move_status(
        db,
        actor,
        "leisure_gym_sites",
        "leisure_gym_site",
        "gym site",
        site,
        status,
        _SITE_TRANSITIONS,
    )
    return get_site(db, code)
