"""Student locker drop-off.

Workwear already owns locker banks and wearer assignments for uniform
exchange; this is the different student shape -- a drop is one bag
left in one locker for collection, optionally spending subscription
credits, and picked up clean with a code that is stored only as a
hash. One live drop per locker, and the locker state follows the
drop so a compartment is never promised twice.
"""

from __future__ import annotations

import hmac

from linenloop import validation as v
from linenloop.careedu_common import (
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
    pickup_hash,
    require_active,
    require_strict_int,
    set_coded_status,
)
from linenloop.careedu_credits import use_credits
from linenloop.careedu_subscriptions import get_subscription
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import list_select

LOCKER_STATUSES = ("available", "occupied", "out_of_service")
DROP_STATUSES = ("dropped", "in_laundry", "ready", "picked_up", "expired")
_DROP_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "dropped": ("in_laundry", "expired"),
    "in_laundry": ("ready",),
    "ready": ("picked_up", "expired"),
    "picked_up": (),
    "expired": (),
}
_LOCKER_SELECT = (
    "SELECT l.*, i.code AS institution_code FROM careedu_lockers l"
    " JOIN careedu_institutions i ON i.id = l.institution_id"
)
_DROP_SELECT = (
    "SELECT d.id, d.code, d.person_id, d.subscription_id, d.locker_id, d.dropped_on,"
    " d.status, d.picked_up_on, d.created_by, d.created_at,"
    " p.code AS person_code, l.code AS locker_code, s.code AS subscription_code"
    " FROM careedu_drops d JOIN careedu_people p ON p.id = d.person_id"
    " JOIN careedu_lockers l ON l.id = d.locker_id"
    " LEFT JOIN careedu_subscriptions s ON s.id = d.subscription_id"
)


@mutation
def add_locker(db: Database, actor: str, code: str, institution_code: str, location: str) -> Row:
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    insert_coded(
        db,
        actor,
        "careedu_lockers",
        "careedu_locker",
        code,
        {
            "institution_id": int(institution["id"]),
            "location": v.require_text(location, "location"),
        },
    )
    return fetch_coded(db, "careedu_lockers", code, "locker", _LOCKER_SELECT + " WHERE l.code = ?")


def list_lockers(
    db: Database, institution_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    checked = v.check_listing(limit, status, LOCKER_STATUSES)
    return list_select(
        db,
        _LOCKER_SELECT,
        "l.code",
        limit,
        ("l.status", checked),
        ("l.institution_id", institution_id),
    )


@mutation
def add_drop(
    db: Database,
    actor: str,
    code: str,
    person_code: str,
    locker_code: str,
    subscription_code: str,
    credits: int,
    pickup_code: str,
    dropped_on: str,
) -> Row:
    """Leave a bag in a locker, spending stated credits if subscribed.

    Credits are spent in the same transaction as the drop, so a drop
    that fails for want of credits leaves no locker occupied and no
    ledger line behind.
    """
    code = v.require_code(code)
    person = fetch_person(db, person_code)
    require_active(person, "person", person_code)
    locker = fetch_coded(db, "careedu_lockers", locker_code, "locker")
    if int(locker["institution_id"]) != int(person["institution_id"]):
        raise ConflictError(f"locker {locker_code} is not at the person's institution")
    if str(locker["status"]) != "available":
        raise ConflictError(f"locker {locker_code} is {locker['status']}, not available")
    day = v.parse_date(dropped_on, "dropped date")
    subscription_id: int | None = None
    spend = require_strict_int(credits, "credits", 0, 100000)
    if subscription_code:
        subscription = get_subscription(db, subscription_code)
        if int(subscription["person_id"]) != int(person["id"]):
            raise ConflictError(f"subscription {subscription_code} is not {person_code}'s")
        subscription_id = int(subscription["id"])
        if spend:
            use_credits(db, actor, subscription_code, spend, day.isoformat(), f"drop {code}")
    elif spend:
        raise ConflictError("credits can only be spent against a named subscription")
    insert_coded(
        db,
        actor,
        "careedu_drops",
        "careedu_drop",
        code,
        {
            "person_id": int(person["id"]),
            "subscription_id": subscription_id,
            "locker_id": int(locker["id"]),
            "dropped_on": day.isoformat(),
            "pickup_code_hash": pickup_hash(pickup_code),
        },
    )
    db.execute("UPDATE careedu_lockers SET status = 'occupied' WHERE id = ?", (locker["id"],))
    return get_drop(db, code)


def get_drop(db: Database, code: str) -> Row:
    """One drop, without its pickup hash -- hashes are not operator data."""
    return fetch_coded(db, "careedu_drops", code, "drop", _DROP_SELECT + " WHERE d.code = ?")


def list_drops(
    db: Database, person_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    person_id = int(fetch_person(db, person_code)["id"]) if person_code else None
    checked = v.check_listing(limit, status, DROP_STATUSES)
    return list_select(
        db,
        _DROP_SELECT,
        "d.dropped_on, d.code",
        limit,
        ("d.status", checked),
        ("d.person_id", person_id),
    )


@mutation
def set_drop_status(db: Database, actor: str, code: str, status: str, on: str) -> Row:
    """Advance a drop; expiry frees the locker, pickup needs the code."""
    day = v.parse_date(on, "status date")
    target = v.require_choice(status, DROP_STATUSES, "status")
    if target == "picked_up":
        raise StateError("pickup goes through pickup_drop so the code is checked")
    drop = get_drop(db, code)
    extra = None
    set_coded_status(
        db,
        actor,
        "careedu_drops",
        "careedu_drop",
        code,
        target,
        DROP_STATUSES,
        _DROP_TRANSITIONS,
        extra=extra,
    )
    if target == "expired":
        db.execute(
            "UPDATE careedu_lockers SET status = 'available' WHERE id = ?",
            (drop["locker_id"],),
        )
    _ = day
    return get_drop(db, code)


@mutation
def pickup_drop(db: Database, actor: str, code: str, pickup_code: str, on: str) -> Row:
    """Collect a ready drop by presenting its pickup code (hash compared)."""
    day = v.parse_date(on, "pickup date")
    drop = get_drop(db, code)
    if str(drop["status"]) != "ready":
        raise StateError(f"drop {code} is {drop['status']}, not ready for pickup")
    if day < v.parse_date(str(drop["dropped_on"]), "dropped date"):
        raise ConflictError("pickup date is before the drop date")
    stored = db.query_one("SELECT pickup_code_hash FROM careedu_drops WHERE code = ?", (code,))
    if stored is None:
        raise StateError(f"drop {code} vanished")
    if not hmac.compare_digest(str(stored["pickup_code_hash"]), pickup_hash(pickup_code)):
        raise ConflictError(f"pickup code does not match drop {code}")
    set_coded_status(
        db,
        actor,
        "careedu_drops",
        "careedu_drop",
        code,
        "picked_up",
        DROP_STATUSES,
        _DROP_TRANSITIONS,
        extra={"picked_up_on": day.isoformat()},
    )
    db.execute("UPDATE careedu_lockers SET status = 'available' WHERE id = ?", (drop["locker_id"],))
    return get_drop(db, code)
