"""Membership tiers, rental credits and the member ledger.

A member joins at a tier -- standard, silver, gold, platinum --
which fixes their discount in basis points and grants opening
rental credits in exact cents. The row snapshots both, so a later
policy change in :mod:`linenloop.attire_common` never reprices an
existing member. Credits are a balance with a proof: granted minus
spent always equals the balance, spending happens only inside a
booking, and cancelling that booking refunds exactly what it took.
Top-ups are explicit grants with a reason in the audit trail, never
a quiet balance edit. An expired or suspended member cannot book
at member terms; the counter can still hire to them as a walk-in,
which is a different, honest price.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_common import (
    TIER_CREDITS_CENTS,
    TIER_DISCOUNT_BPS,
    require_cents,
    require_date_order,
    tier,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

MEMBER_STATUSES = ("active", "suspended", "expired")
_MEMBER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "expired"),
    "suspended": ("active", "expired"),
    "expired": ("active",),
}
_SELECT = "SELECT x.* FROM attire_members x"


@mutation
def add_member(
    db: Database,
    actor: str,
    code: str,
    name: str,
    tier_name: str,
    joined_on: str,
    expires_on: str,
) -> Row:
    """Join a member at a tier, granting its opening credits."""
    code = v.require_code(code, "member code")
    joined = v.parse_date(joined_on, "joined on")
    expires = v.parse_date(expires_on, "expires on")
    require_date_order(joined, expires, "joined on", "expires on")
    if expires == joined:
        raise ConflictError("membership must run at least one day past joining")
    checked_tier = tier(tier_name)
    opening = TIER_CREDITS_CENTS[checked_tier]
    create_coded(
        db,
        actor,
        "attire_members",
        "attire_member",
        "member",
        {
            "code": code,
            "name": v.require_text(name, "member name"),
            "tier": checked_tier,
            "discount_bps": TIER_DISCOUNT_BPS[checked_tier],
            "credits_balance_cents": opening,
            "credits_granted_cents": opening,
            "joined_on": joined.isoformat(),
            "expires_on": expires.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        detail={"code": code, "tier": checked_tier, "opening_credits_cents": opening},
    )
    return get_member(db, code)


def get_member(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "member")


def list_members(
    db: Database,
    status: str | None = None,
    tier_name: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, MEMBER_STATUSES)
    checked_tier = tier(tier_name) if tier_name else None
    return list_select(
        db, _SELECT, "x.code", limit, ("x.status", cleaned), ("x.tier", checked_tier)
    )


def member_detail(db: Database, code: str, as_of: str = "") -> Row:
    """One member with booking counts and days to expiry if dated."""
    member = get_member(db, code)
    counts = db.query_one(
        "SELECT COUNT(*) AS bookings,"
        " COALESCE(SUM(CASE WHEN status IN ('reserved', 'confirmed', 'dispatched')"
        "   THEN 1 ELSE 0 END), 0) AS open_bookings,"
        " COALESCE(SUM(credits_used_cents), 0) AS credits_on_bookings_cents"
        " FROM attire_bookings WHERE member_id = ?",
        (member["id"],),
    )
    if counts is None:  # aggregate without GROUP BY always returns a row
        raise StateError("aggregate query returned no row")
    member.update({key: int(counts[key]) for key in counts})
    if as_of:
        day = v.parse_date(as_of, "as of date")
        member["days_to_expiry"] = (date.fromisoformat(str(member["expires_on"])) - day).days
    return member


@mutation
def add_credits(db: Database, actor: str, code: str, amount_cents: int, reason: str) -> Row:
    """Grant rental credits with a stated reason, audited."""
    member = get_member(db, code)
    if member["status"] == "expired":
        raise StateError(f"member {code} is expired; renew before granting credits")
    amount = require_cents(amount_cents, "credits amount", 1)
    cleaned_reason = v.require_text(reason, "credits reason")
    db.execute(
        "UPDATE attire_members SET credits_balance_cents = credits_balance_cents + ?,"
        " credits_granted_cents = credits_granted_cents + ? WHERE id = ?",
        (amount, amount, member["id"]),
    )
    audit_row(
        db,
        actor,
        "attire_member.credits_grant",
        "attire_member",
        int(member["id"]),
        {"code": code, "amount_cents": amount, "reason": cleaned_reason},
    )
    return get_member(db, code)


@mutation
def set_member_tier(db: Database, actor: str, code: str, tier_name: str) -> Row:
    """Move a member to another tier, repricing future bookings only.

    The discount snapshot follows the new tier; credits already
    granted stay granted, because taking back spent-or-banked
    credits on a downgrade would break the granted-minus-spent
    proof. An upgrade grants the difference in opening credits, so
    upgrading is never worse than rejoining.
    """
    member = get_member(db, code)
    checked_tier = tier(tier_name)
    if checked_tier == member["tier"]:
        raise StateError(f"member {code} is already {checked_tier}")
    grant = max(0, TIER_CREDITS_CENTS[checked_tier] - TIER_CREDITS_CENTS[str(member["tier"])])
    db.execute(
        "UPDATE attire_members SET tier = ?, discount_bps = ?,"
        " credits_balance_cents = credits_balance_cents + ?,"
        " credits_granted_cents = credits_granted_cents + ? WHERE id = ?",
        (checked_tier, TIER_DISCOUNT_BPS[checked_tier], grant, grant, member["id"]),
    )
    audit_row(
        db,
        actor,
        "attire_member.tier",
        "attire_member",
        int(member["id"]),
        {"code": code, "from": member["tier"], "to": checked_tier, "grant_cents": grant},
    )
    return get_member(db, code)


@mutation
def set_member_status(db: Database, actor: str, code: str, status: str) -> Row:
    member = get_member(db, code)
    target = v.require_choice(status, MEMBER_STATUSES, "status")
    move_status(
        db,
        actor,
        "attire_members",
        "attire_member",
        "member",
        member,
        target,
        _MEMBER_TRANSITIONS,
    )
    return get_member(db, code)


def require_bookable_member(member: Row, starts_on: date) -> None:
    """Member terms apply only to an active, unexpired membership."""
    if member["status"] != "active":
        raise ConflictError(f"member {member['code']} is {member['status']}, not active")
    if starts_on > date.fromisoformat(str(member["expires_on"])):
        raise ConflictError(
            f"member {member['code']} expires on {member['expires_on']},"
            f" before the hire starts on {starts_on}"
        )


def spend_credits(db: Database, member_id: int, amount_cents: int) -> None:
    """Debit credits inside a booking; balance can never go negative."""
    if amount_cents == 0:
        return
    cursor = db.execute(
        "UPDATE attire_members SET credits_balance_cents = credits_balance_cents - ?,"
        " credits_spent_cents = credits_spent_cents + ?"
        " WHERE id = ? AND credits_balance_cents >= ?",
        (amount_cents, amount_cents, member_id, amount_cents),
    )
    if cursor.rowcount != 1:
        raise ConflictError("member credits balance cannot cover this booking")


def refund_credits(db: Database, member_id: int, amount_cents: int) -> None:
    """Return credits from a cancelled booking, restoring the proof."""
    if amount_cents == 0:
        return
    db.execute(
        "UPDATE attire_members SET credits_balance_cents = credits_balance_cents + ?,"
        " credits_spent_cents = credits_spent_cents - ? WHERE id = ?",
        (amount_cents, amount_cents, member_id),
    )
