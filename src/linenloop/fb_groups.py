"""Multi-site restaurant groups with central billing.

A group is a billing umbrella: one billing customer receives the
central invoice, member sites (each still its own customer/site, so
franchise sites keep their identity) carry explicit share basis
points for fixed costs. Shares are stated per member and must sum
to 10000 before money moves -- a split that quietly normalises
97% into 100% bills somebody for a share they never agreed. A site
belongs to at most one active group at a time.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.foodbev_common import (
    GROUP_SELECT,
    active_customer,
    active_site,
    fetch_group,
    require_bps,
    require_cents,
    split_cumulative,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    list_by_status,
    record_status_change,
)

GROUP_STATUSES = ("active", "suspended", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
_MEMBER_SELECT = (
    "SELECT m.*, cu.code AS customer_code, s.code AS site_code, s.name AS site_name"
    " FROM restaurant_group_sites m"
    " JOIN customers cu ON cu.id = m.customer_id"
    " JOIN customer_sites s ON s.id = m.site_id"
)


def group_members(db: Database, group_id: int, active_only: bool = False) -> list[Row]:
    sql = _MEMBER_SELECT + " WHERE m.group_id = ?"
    if active_only:
        sql += " AND m.status = 'active'"
    return db.query(sql + " ORDER BY cu.code, s.code", (group_id,))


def _decorate(db: Database, row: Row) -> Row:
    members = group_members(db, int(row["id"]))
    row["members"] = members
    row["active_members"] = sum(1 for m in members if m["status"] == "active")
    row["share_bps_total"] = sum(int(m["share_bps"]) for m in members if m["status"] == "active")
    row["shares_complete"] = row["share_bps_total"] == 10000
    return row


@mutation
def add_group(
    db: Database,
    actor: str,
    code: str,
    name: str,
    billing_customer_code: str,
    fixed_fee_cents: int,
) -> Row:
    """Open a group. The per-period fixed fee is explicit, even if
    it is zero -- zero stated is a commercial decision, zero
    defaulted is an oversight."""
    code = v.require_code(code)
    billing = active_customer(db, billing_customer_code)
    fee = require_cents(fixed_fee_cents, "fixed fee")
    ensure_new_code(db, "restaurant_groups", code, "restaurant group")
    cursor = db.execute(
        "INSERT INTO restaurant_groups (code, name, billing_customer_id,"
        " fixed_fee_cents, actor, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, v.require_text(name, "name"), billing["id"], fee, actor, utc_now()),
    )
    db.audit(
        actor,
        "restaurant_group.add",
        "restaurant_group",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_group(db, code)


def get_group(db: Database, code: str) -> Row:
    return _decorate(db, fetch_group(db, code))


def list_groups(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    rows = list_by_status(db, GROUP_SELECT, "g", GROUP_STATUSES, status, limit)
    return [_decorate(db, row) for row in rows]


@mutation
def set_group_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, GROUP_STATUSES, "status")
    row = fetch_group(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "restaurant group", code)
    if status == "closed":
        members = group_members(db, int(row["id"]), active_only=True)
        if members:
            raise ConflictError(
                f"group {code} still has {len(members)} active member site(s);"
                " remove them before closing"
            )
        open_runs = db.query_one(
            "SELECT COUNT(*) AS n FROM fb_billing_runs WHERE group_id = ? AND status = 'draft'",
            (row["id"],),
        )
        if open_runs and int(open_runs["n"]) > 0:
            raise ConflictError(f"group {code} has draft billing run(s); finalise or cancel")
    record_status_change(db, actor, "restaurant_groups", "restaurant_group", code, row, status)
    return get_group(db, code)


@mutation
def add_group_member(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    share_bps: int,
    joined_on: str,
) -> Row:
    """Add a member site with its stated fixed-cost share."""
    share = require_bps(share_bps, "share basis points")
    if share == 0:
        raise ValidationError("share basis points must be positive; a free member is not a member")
    joined = v.parse_date(joined_on, "joined date")
    group = fetch_group(db, code)
    if group["status"] != "active":
        raise StateError(f"group {code} is {group['status']}; members join an active group")
    site = active_site(db, customer_code, site_code)
    elsewhere = db.query_one(
        "SELECT g.code AS group_code FROM restaurant_group_sites m"
        " JOIN restaurant_groups g ON g.id = m.group_id"
        " WHERE m.site_id = ? AND m.status = 'active'",
        (site["id"],),
    )
    if elsewhere:
        raise ConflictError(
            f"site {customer_code}/{site_code} already belongs to group"
            f" {elsewhere['group_code']}; a site is billed centrally once"
        )
    total = sum(int(m["share_bps"]) for m in group_members(db, int(group["id"]), True))
    if total + share > 10000:
        raise ConflictError(
            f"shares would total {total + share} bps; the group is already"
            f" {10000 - total} bps from fully allocated"
        )
    cursor = db.execute(
        "INSERT INTO restaurant_group_sites (group_id, customer_id, site_id, share_bps,"
        " joined_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (group["id"], site["customer_id"], site["id"], share, joined.isoformat(), actor, utc_now()),
    )
    db.audit(
        actor,
        "restaurant_group.member_add",
        "restaurant_group",
        int(group["id"]),
        {
            "code": code,
            "site": f"{customer_code}/{site_code}",
            "share_bps": share,
            "member_id": int(cursor.lastrowid or 0),
        },
    )
    return get_group(db, code)


@mutation
def remove_group_member(
    db: Database, actor: str, code: str, customer_code: str, site_code: str, left_on: str
) -> Row:
    left = v.parse_date(left_on, "left date")
    group = fetch_group(db, code)
    site = active_site(db, customer_code, site_code)
    member = db.query_one(
        "SELECT * FROM restaurant_group_sites WHERE group_id = ? AND site_id = ?"
        " AND status = 'active'",
        (group["id"], site["id"]),
    )
    if member is None:
        raise ConflictError(f"site {customer_code}/{site_code} is not an active member of {code}")
    if left < v.parse_date(str(member["joined_on"]), "joined date"):
        raise ValidationError("left date must not be before the joined date")
    db.execute(
        "UPDATE restaurant_group_sites SET status = 'left', left_on = ? WHERE id = ?",
        (left.isoformat(), member["id"]),
    )
    db.audit(
        actor,
        "restaurant_group.member_leave",
        "restaurant_group",
        int(group["id"]),
        {"code": code, "site": f"{customer_code}/{site_code}"},
    )
    return get_group(db, code)


def split_preview(db: Database, code: str, amount_cents: int) -> dict[str, object]:
    """How an amount splits across active members, exactly.

    Refuses unless shares sum to 10000: previewing a split that
    cannot be billed would only rehearse a wrong number.
    """
    amount = require_cents(amount_cents, "amount")
    group = get_group(db, code)
    members = [m for m in group["members"] if m["status"] == "active"]
    if not members:
        raise ConflictError(f"group {code} has no active members to split across")
    if not group["shares_complete"]:
        raise ConflictError(
            f"group {code} shares total {group['share_bps_total']} bps, not 10000;"
            " state the missing share before splitting money"
        )
    shares = split_cumulative(amount, [int(m["share_bps"]) for m in members])
    lines = [
        {
            "customer_code": m["customer_code"],
            "site_code": m["site_code"],
            "share_bps": m["share_bps"],
            "amount_cents": share,
        }
        for m, share in zip(members, shares, strict=True)
    ]
    return {"code": code, "amount_cents": amount, "lines": lines, "total_cents": sum(shares)}
