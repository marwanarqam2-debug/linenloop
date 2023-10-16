"""Shift bidding: open shifts, bids, and a gated award algorithm.

An open shift is work nobody is rostered for yet -- a sickness cover,
a peak day, an extra route. Staff bid with a preference rank; the
award ranks only bidders who pass every existing rostering gate
(active, training, licence/medical, approved leave, rest and hours
rules via :func:`linenloop.roster.assignment_problems`) plus this
round's skill gate, then applies the shift's documented policy
(fairness rotation, seniority, or bidder preference). Awarding writes
real roster shifts through ``roster.assign_shift``, so an award can
never create a roster the assignment gate would have refused.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.rostering import ShiftInterval, validate_interval
from linenloop.skills_matrix import get_skill
from linenloop.staff import STAFF_ROLES, get_staff
from linenloop.workforce_common import (
    AWARD_POLICIES,
    require_level,
)

OPEN_SHIFT_STATUSES = ("open", "awarded", "cancelled", "closed")
BID_STATUSES = ("pending", "awarded", "rejected", "withdrawn", "ineligible")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("awarded", "cancelled", "closed"),
    "awarded": (),
    "cancelled": (),
    "closed": (),
}
_SELECT = (
    "SELECT o.*, p.code AS plant_code, k.code AS skill_code, a.code AS absence_code"
    " FROM open_shifts o LEFT JOIN plants p ON p.id = o.plant_id"
    " LEFT JOIN workforce_skills k ON k.id = o.skill_id"
    " LEFT JOIN absence_cases a ON a.id = o.absence_case_id"
)
# Fairness looks back one quarter: long enough to rotate peak work,
# short enough that last year's awards do not haunt this year's bids.
RECENT_AWARD_DAYS = 90


@mutation
def post_open_shift(
    db: Database,
    actor: str,
    code: str,
    role: str,
    starts_at: str,
    ends_at: str,
    plant_code: str | None = None,
    break_minutes: int = 30,
    headcount: int = 1,
    skill_code: str | None = None,
    min_level: int = 1,
    award_policy: str = "fairness",
    bidding_closes_at: str | None = None,
    absence_code: str | None = None,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "open shift code")
    role = v.require_choice(role, STAFF_ROLES, "role")
    starts, ends = v.parse_moment(starts_at, "shift start"), v.parse_moment(ends_at, "shift end")
    breaks = v.require_int(break_minutes, "break minutes", 0, 720)
    validate_interval(ShiftInterval(code, starts, ends, breaks))
    closes = v.parse_moment(bidding_closes_at, "bidding closes") if bidding_closes_at else None
    if closes is not None and closes >= starts:
        raise ValidationError("bidding must close before the shift starts")
    skill_id = None
    if skill_code:
        skill = get_skill(db, skill_code)
        if skill["status"] != "active":
            raise StateError(f"skill {skill_code} is retired; it cannot gate a shift")
        skill_id = int(skill["id"])
    absence_id = None
    if absence_code:
        absence = fetch_by_code(
            db,
            "SELECT * FROM absence_cases WHERE code = ?",
            absence_code,
            "absence case",
            "absence code",
        )
        absence_id = int(absence["id"])
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "open_shifts", code, "open shift")
    cursor = db.execute(
        "INSERT INTO open_shifts (code, plant_id, role, starts_at, ends_at, break_minutes,"
        " headcount, skill_id, min_level, award_policy, bidding_closes_at, absence_case_id,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            role,
            starts.isoformat(timespec="minutes"),
            ends.isoformat(timespec="minutes"),
            break_minutes,
            v.require_int(headcount, "headcount", 1, 100),
            skill_id,
            require_level(min_level, "minimum level"),
            v.require_choice(award_policy, AWARD_POLICIES, "award policy"),
            closes.isoformat(timespec="minutes") if closes else None,
            absence_id,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "workforce.open_shift_post",
        "open_shift",
        int(cursor.lastrowid or 0),
        {"code": code, "role": role},
    )
    return get_open_shift(db, code)


def get_open_shift(db: Database, code: str) -> Row:
    row = fetch_by_code(db, f"{_SELECT} WHERE o.code = ?", code, "open shift", "open shift code")
    bids = db.query_one(
        "SELECT COUNT(*) AS n FROM shift_bids WHERE open_shift_id = ? AND status = 'pending'",
        (row["id"],),
    )
    awards = db.query_one(
        "SELECT COUNT(*) AS n FROM shift_awards WHERE open_shift_id = ?", (row["id"],)
    )
    return {
        **row,
        "pending_bids": int(bids["n"]) if bids else 0,
        "awards": int(awards.get("n", 0)) if awards else 0,
        "paid_minutes": _interval(row).paid_minutes,
    }


def list_open_shifts(
    db: Database,
    status: str | None = None,
    plant_code: str | None = None,
    role: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, OPEN_SHIFT_STATUSES)
    if role is not None:
        role = v.require_choice(role, STAFF_ROLES, "role")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR o.status = ?) AND (? IS NULL OR p.code = ?)"
        " AND (? IS NULL OR o.role = ?) ORDER BY o.starts_at, o.code LIMIT ?",
        (status, status, plant_code, plant_code, role, role, limit),
    )


def _interval(shift: Row) -> ShiftInterval:
    return ShiftInterval(
        str(shift["code"]),
        datetime.fromisoformat(str(shift["starts_at"])),
        datetime.fromisoformat(str(shift["ends_at"])),
        int(shift["break_minutes"]),
    )


@mutation
def cancel_open_shift(db: Database, actor: str, code: str) -> Row:
    shift = get_open_shift(db, code)
    check_transition(str(shift["status"]), "cancelled", _TRANSITIONS, "open shift", code)
    db.execute("UPDATE open_shifts SET status = 'cancelled' WHERE id = ?", (shift["id"],))
    db.execute(
        "UPDATE shift_bids SET status = 'rejected', reason = 'shift cancelled',"
        " decided_at = ? WHERE open_shift_id = ? AND status = 'pending'",
        (utc_now(), shift["id"]),
    )
    db.audit(actor, "workforce.open_shift_cancel", "open_shift", int(shift["id"]), {"code": code})
    return get_open_shift(db, code)


@mutation
def place_bid(
    db: Database, actor: str, shift_code: str, staff_code: str, preference_rank: int = 1
) -> Row:
    """Bid, or revive a withdrawn bid; eligibility is judged at award.

    Bidding itself is cheap and ungated -- a person may bid before a
    certificate renews -- but the award re-checks every gate, and a
    bid that fails there is recorded ineligible with its reasons.
    """
    shift, member = get_open_shift(db, shift_code), get_staff(db, staff_code)
    if shift["status"] != "open":
        raise StateError(f"open shift {shift_code} is {shift['status']}; bidding is closed")
    if member["status"] == "left":
        raise StateError(f"{staff_code} has left; they cannot bid")
    rank = v.require_int(preference_rank, "preference rank", 1, 100)
    existing = db.query_one(
        "SELECT * FROM shift_bids WHERE open_shift_id = ? AND staff_id = ?",
        (shift["id"], member["id"]),
    )
    if existing and existing["status"] == "pending":
        raise ConflictError(f"{staff_code} already has a pending bid on {shift_code}")
    if existing and existing["status"] in ("awarded", "ineligible", "rejected"):
        raise ConflictError(f"{staff_code} bid on {shift_code} is already {existing['status']}")
    if existing:  # withdrawn: revive rather than duplicate the row
        db.execute(
            "UPDATE shift_bids SET status = 'pending', preference_rank = ?, reason = '',"
            " decided_at = NULL WHERE id = ?",
            (rank, existing["id"]),
        )
        bid_id = int(existing["id"])
    else:
        cursor = db.execute(
            "INSERT INTO shift_bids (open_shift_id, staff_id, preference_rank, created_at)"
            " VALUES (?, ?, ?, ?)",
            (shift["id"], member["id"], rank, utc_now()),
        )
        bid_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "workforce.bid_place",
        "shift_bid",
        bid_id,
        {"shift": shift_code, "staff": staff_code},
    )
    return get_bid(db, bid_id)


def get_bid(db: Database, bid_id: int) -> Row:
    row = db.query_one(
        "SELECT b.*, o.code AS shift_code, s.code AS staff_code FROM shift_bids b"
        " JOIN open_shifts o ON o.id = b.open_shift_id JOIN staff s ON s.id = b.staff_id"
        " WHERE b.id = ?",
        (bid_id,),
    )
    if row is None:
        raise NotFoundError(f"no such bid: {bid_id}")
    return row


def list_bids(
    db: Database,
    shift_code: str | None = None,
    staff_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, BID_STATUSES)
    return db.query(
        "SELECT b.*, o.code AS shift_code, s.code AS staff_code, s.name AS staff_name"
        " FROM shift_bids b JOIN open_shifts o ON o.id = b.open_shift_id"
        " JOIN staff s ON s.id = b.staff_id WHERE (? IS NULL OR o.code = ?)"
        " AND (? IS NULL OR s.code = ?) AND (? IS NULL OR b.status = ?)"
        " ORDER BY o.starts_at, s.code LIMIT ?",
        (shift_code, shift_code, staff_code, staff_code, status, status, limit),
    )


@mutation
def withdraw_bid(db: Database, actor: str, shift_code: str, staff_code: str) -> Row:
    shift, member = get_open_shift(db, shift_code), get_staff(db, staff_code)
    bid = db.query_one(
        "SELECT * FROM shift_bids WHERE open_shift_id = ? AND staff_id = ?",
        (shift["id"], member["id"]),
    )
    if bid is None:
        raise ConflictError(f"{staff_code} has no bid on {shift_code} to withdraw")
    if bid["status"] != "pending":
        raise StateError(f"bid on {shift_code} is {bid['status']}; it cannot be withdrawn")
    db.execute(
        "UPDATE shift_bids SET status = 'withdrawn', decided_at = ? WHERE id = ?",
        (utc_now(), bid["id"]),
    )
    db.audit(
        actor,
        "workforce.bid_withdraw",
        "shift_bid",
        int(bid["id"]),
        {"shift": shift_code, "staff": staff_code},
    )
    return get_bid(db, int(bid["id"]))
