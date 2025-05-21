"""Loyalty points: earn, burn, expire and adjust on one ledger.

The signed ledger is the truth: every earn, burn, expiry, clawback
and manual adjustment is a row with the balance after it, and the
member's points balance is the exact sum. Lifetime earned points
count ``earn`` rows only, so goodwill adjustments never inflate a
tier and clawbacks never demote one. Earn is one point per 100
cents spent scaled by tier and floored; burn is priced in the
orders module (one cent per point, whole hundreds, half the
subtotal at most). Points expire only on stated inactivity: no
earn inside the window expires the whole balance, named as such.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.retail_common import (
    audit,
    earn_points,
    insert_child_row,
    parse_day,
    require_count,
    require_signed,
    stamp,
    tier_for,
)
from linenloop.retail_members import get_member, get_member_row

_KINDS = ("earn", "burn", "expire", "adjust", "refund_credit", "clawback")


def apply_points(
    db: Database,
    actor: str,
    member: Row,
    kind: str,
    points: int,
    on_date: str,
    reference: str,
    reason: str = "",
) -> int:
    """Append one ledger row and move the mirror; return balance.

    The caller owns the business rule (how many points and why);
    this owns the invariant that the balance never goes negative
    and the mirror always equals the ledger sum.
    """
    if kind not in _KINDS:
        raise StateError(f"unknown loyalty ledger kind: {kind}")
    if points == 0:
        return int(member["points_balance"])
    balance = int(member["points_balance"]) + points
    if balance < 0:
        raise ValidationError(
            f"member {member['code']} holds {member['points_balance']} points;"
            f" {points} would overdraw the balance"
        )
    insert_child_row(
        db,
        "retail_loyalty_ledger",
        {
            "member_id": member["id"],
            "kind": kind,
            "points": points,
            "balance_after": balance,
            "on_date": on_date,
            "reference": v.require_text(reference, "reference", 100),
            "reason": v.optional_text(reason, "reason", 500),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    lifetime = int(member["lifetime_points"]) + (points if kind == "earn" else 0)
    db.execute(
        "UPDATE retail_members SET points_balance = ?, lifetime_points = ? WHERE id = ?",
        (balance, lifetime, member["id"]),
    )
    member["points_balance"] = balance
    member["lifetime_points"] = lifetime
    audit(
        db,
        actor,
        f"retail_loyalty.{kind}",
        "retail_member",
        int(member["id"]),
        {"code": member["code"], "points": points, "balance_after": balance},
    )
    return balance


def earn_for_spend(
    db: Database, actor: str, member: Row, amount_cents: int, on_date: str, reference: str
) -> int:
    """Mint tier-scaled points for a spend; return points earned."""
    points = earn_points(amount_cents, int(member["lifetime_points"]))
    if points:
        apply_points(db, actor, member, "earn", points, on_date, reference)
    return points


def loyalty_statement(db: Database, code: str) -> dict[str, object]:
    """The ledger, its sum, and the mirror, reconciled or named."""
    member = get_member(db, code)
    entries = db.query(
        "SELECT * FROM retail_loyalty_ledger WHERE member_id = ? ORDER BY id",
        (member["id"],),
    )
    ledger_balance = sum(int(entry["points"]) for entry in entries)
    earned = sum(int(e["points"]) for e in entries if e["kind"] == "earn")
    burned = -sum(int(e["points"]) for e in entries if e["kind"] == "burn")
    expired = -sum(int(e["points"]) for e in entries if e["kind"] == "expire")
    return {
        "member_code": code,
        "tier": member["tier"],
        "earn_multiplier_bps": member["earn_multiplier_bps"],
        "points_balance": member["points_balance"],
        "ledger_balance": ledger_balance,
        "lifetime_points": member["lifetime_points"],
        "earned_points": earned,
        "burned_points": burned,
        "expired_points": expired,
        "entries": entries,
        "reconciled": ledger_balance == member["points_balance"]
        and earned == member["lifetime_points"],
    }


@mutation
def adjust_points(
    db: Database,
    actor: str,
    code: str,
    points: int,
    on_date: str,
    reference: str,
    reason: str,
) -> dict[str, object]:
    """Goodwill or correction, signed, with a stated reason.

    Adjustments move the balance but never lifetime points, so a
    goodwill grant cannot buy a tier.
    """
    member = get_member_row(db, code)
    if member["status"] == "closed":
        raise StateError(f"member {code} is closed; points cannot move")
    checked = require_signed(points, "points")
    parse_day(on_date, "on")
    if not reason.strip():
        raise ValidationError("adjusting points needs a reason")
    apply_points(db, actor, member, "adjust", checked, on_date.strip(), reference, reason)
    return loyalty_statement(db, code)


@mutation
def expire_points(
    db: Database, actor: str, code: str, as_of: str, inactive_days: int = 365
) -> dict[str, object]:
    """Expire the whole balance after stated earn inactivity.

    Any earn strictly inside the window keeps the balance alive;
    the result names the last earn date either way.
    """
    member = get_member_row(db, code)
    as_of_day = parse_day(as_of, "as of")
    window = v.require_strict_int(inactive_days, "inactive days", 1, 3650)
    last = db.query_one(
        "SELECT MAX(on_date) AS last_earn FROM retail_loyalty_ledger"
        " WHERE member_id = ? AND kind = 'earn'",
        (member["id"],),
    )
    last_earn = str(last["last_earn"]) if last and last["last_earn"] else ""
    cutoff = as_of_day - timedelta(days=window)
    balance = int(member["points_balance"])
    expired = 0
    if balance > 0 and (not last_earn or parse_day(last_earn) <= cutoff):
        apply_points(
            db,
            actor,
            member,
            "expire",
            -balance,
            as_of.strip(),
            f"expire-{as_of.strip()}",
            f"no earn within {window} days",
        )
        expired = balance
    tier, _multiplier, _next, _to_next = tier_for(int(member["lifetime_points"]))
    return {
        "member_code": code,
        "tier": tier,
        "as_of": as_of.strip(),
        "inactive_days": window,
        "last_earn_on": last_earn,
        "expired_points": expired,
        "points_balance": int(member["points_balance"]),
    }


def clawback_points(
    db: Database,
    actor: str,
    member: Row,
    points: int,
    on_date: str,
    reference: str,
    reason: str,
) -> int:
    """Reverse earned points on refunded spend, capped at balance.

    A consumer who already burned the points cannot be overdrawn;
    the shortfall is the house's, and the amount actually clawed
    back is returned so the refund record states it exactly.
    """
    wanted = require_count(points, "clawback points", 0)
    taken = min(wanted, int(member["points_balance"]))
    if taken:
        apply_points(db, actor, member, "clawback", -taken, on_date, reference, reason)
    return taken
