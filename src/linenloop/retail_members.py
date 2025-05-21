"""Consumer members: the people behind subscriptions and orders.

A member is a consumer account, not an industrial customer: name,
contact details as entered, a status, and the two loyalty mirrors
(points balance and lifetime earned) that the loyalty ledger
answers for. Closing a member with a points balance or a live
subscription is refused -- the balance is a liability to the
consumer, not a number to quietly drop.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import check_transition, record_status_change
from linenloop.retail_common import (
    MEMBER_STATUSES,
    create_row,
    get_row,
    list_rows,
    stamp,
    tier_for,
)

_SELECT = "SELECT x.* FROM retail_members x"
_TRANSITIONS = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}


@mutation
def add_member(
    db: Database,
    actor: str,
    code: str,
    name: str,
    email: str = "",
    phone: str = "",
) -> dict[str, object]:
    """Register a consumer member at bronze with no points."""
    code = v.require_code(code, "member code")
    create_row(
        db,
        actor,
        "retail_members",
        "retail_member",
        "member",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "email": v.require_email(email),
            "phone": v.optional_text(phone, "phone", 40),
            "status": "active",
            "points_balance": 0,
            "lifetime_points": 0,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code},
    )
    return get_member(db, code)


def get_member_row(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "member")


def get_member(db: Database, code: str) -> dict[str, object]:
    """One member with tier, earn multiplier and distance to next."""
    row = get_member_row(db, code)
    tier, multiplier, next_tier, to_next = tier_for(int(row["lifetime_points"]))
    active_subs = db.query_one(
        "SELECT COUNT(*) AS n FROM retail_subscriptions WHERE member_id = ? AND status = 'active'",
        (row["id"],),
    )
    return {
        **row,
        "tier": tier,
        "earn_multiplier_bps": multiplier,
        "next_tier": next_tier or "",
        "points_to_next_tier": to_next,
        "active_subscriptions": int(active_subs["n"]) if active_subs else 0,
    }


def list_members(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, MEMBER_STATUSES)
    return list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))


def require_active_member(db: Database, code: str) -> Row:
    row = get_member_row(db, code)
    if row["status"] != "active":
        raise StateError(f"member {code} is {row['status']}; trade needs an active member")
    return row


@mutation
def set_member_status(db: Database, actor: str, code: str, status: str) -> dict[str, object]:
    """Suspend, reactivate or close a member; closed is terminal."""
    status = v.require_choice(status, MEMBER_STATUSES, "status")
    row = get_member_row(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "member", code)
    if status == "closed":
        if int(row["points_balance"]) > 0:
            raise StateError(
                f"member {code} still holds {row['points_balance']} points;"
                " burn or expire them before closing"
            )
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM retail_subscriptions"
            " WHERE member_id = ? AND status IN ('active','paused')",
            (row["id"],),
        )
        if live and int(live["n"]):
            raise StateError(f"member {code} has a live subscription; cancel it first")
    record_status_change(db, actor, "retail_members", "retail_member", code, row, status)
    return get_member(db, code)
