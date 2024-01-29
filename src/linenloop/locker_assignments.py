"""Locker assignments: which wearer holds which compartment.

One active assignment per locker (partial unique index plus the
domain check), and one active locker of each compartment kind per
wearer per site: a wearer needs one clean and one soiled
compartment, not three clean ones while a colleague has none.
Assignment requires the wearer to belong to the bank's customer
and to work at the bank's site -- a locker at another site is not
a wardrobe, it is a commute.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.locker_banks import active_bank, get_locker
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.uniforms import get_wearer

ASSIGNMENT_STATUSES = ("active", "released")

_SELECT = (
    "SELECT la.*, l.code AS locker_code, l.compartment_kind,"
    " b.code AS bank_code, wr.code AS wearer_code"
    " FROM locker_assignments la"
    " JOIN lockers l ON l.id = la.locker_id"
    " JOIN locker_banks b ON b.id = l.bank_id"
    " JOIN wearers wr ON wr.id = la.wearer_id"
)


@mutation
def assign_locker(
    db: Database,
    actor: str,
    code: str,
    locker_code: str,
    wearer_code: str,
    assigned_on: str,
    key_ref: str = "",
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "locker_assignments", code, "locker assignment")
    locker = get_locker(db, locker_code)
    bank = active_bank(db, str(locker["bank_code"]))
    if locker["status"] != "available":
        raise StateError(f"locker {locker_code} is {locker['status']}, not available")
    wearer = w.wearer_of_customer(db, wearer_code, str(locker["customer_code"]))
    if wearer["site_id"] is None:
        raise StateError(f"wearer {wearer_code} has no site; assign a site before a locker")
    if int(wearer["site_id"]) != int(bank["site_id"]):
        raise StateError(
            f"wearer {wearer_code} works at {wearer['site_code']},"
            f" bank {bank['code']} is at {bank['site_code']}"
        )
    assigned = w.parse_day(assigned_on, "assigned date")
    same_kind = db.query_one(
        "SELECT l.code FROM locker_assignments la"
        " JOIN lockers l ON l.id = la.locker_id"
        " JOIN locker_banks b ON b.id = l.bank_id"
        " WHERE la.wearer_id = ? AND la.status = 'active'"
        " AND l.compartment_kind = ? AND b.site_id = ?",
        (wearer["id"], locker["compartment_kind"], bank["site_id"]),
    )
    if same_kind is not None:
        raise ConflictError(
            f"wearer {wearer_code} already holds {locker['compartment_kind']}"
            f" locker {same_kind['code']} at this site"
        )
    cursor = db.execute(
        "INSERT INTO locker_assignments (code, locker_id, wearer_id,"
        " assigned_on, key_ref, assigned_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            locker["id"],
            wearer["id"],
            assigned.isoformat(),
            v.optional_text(key_ref, "key reference", 100),
            actor,
            utc_now(),
        ),
    )
    db.execute("UPDATE lockers SET status = 'assigned' WHERE id = ?", (locker["id"],))
    db.audit(
        actor,
        "locker_assignment.assign",
        "locker_assignment",
        int(cursor.lastrowid or 0),
        {"code": code, "locker": locker_code, "wearer": wearer_code},
    )
    return get_assignment(db, code)


def get_assignment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _SELECT + " WHERE la.code = ?", code, "locker assignment", "assignment code"
    )


@mutation
def release_locker(db: Database, actor: str, code: str, released_on: str, note: str = "") -> Row:
    """Release an assignment; the locker returns to available.

    Releasing with garments still planned on a collection round is
    refused: the round would arrive at a locker nobody owns.
    """
    assignment = get_assignment(db, code)
    if assignment["status"] != "active":
        raise StateError(f"assignment {code} is already released")
    released = w.parse_day(released_on, "released date")
    w.check_date_order(
        w.parse_day(str(assignment["assigned_on"]), "assigned date"),
        released,
        "assigned date",
        "released date",
    )
    pending = db.query_one(
        "SELECT COUNT(*) AS n FROM collection_round_lines rl"
        " JOIN collection_rounds r ON r.id = rl.round_id"
        " WHERE rl.locker_id = ? AND rl.status = 'pending'"
        " AND r.status IN ('planned', 'in_progress')",
        (assignment["locker_id"],),
    )
    if pending and int(pending["n"]) > 0:
        raise ConflictError(
            f"locker {assignment['locker_code']} has {pending['n']} pending"
            " collection line(s); finish or cancel the round first"
        )
    db.execute(
        "UPDATE locker_assignments SET status = 'released', released_on = ? WHERE id = ?",
        (released.isoformat(), assignment["id"]),
    )
    db.execute(
        "UPDATE lockers SET status = 'available' WHERE id = ?",
        (assignment["locker_id"],),
    )
    db.audit(
        actor,
        "locker_assignment.release",
        "locker_assignment",
        int(assignment["id"]),
        {"code": code, "locker": assignment["locker_code"], "note": note},
    )
    return get_assignment(db, code)


def list_assignments(
    db: Database,
    wearer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, ASSIGNMENT_STATUSES)
    if wearer_code is not None:
        get_wearer(db, wearer_code)
    return list_select(
        db, _SELECT, "la.code", limit, ("wr.code", wearer_code), ("la.status", status)
    )


def wearer_lockers(db: Database, wearer_code: str) -> list[Row]:
    """A wearer's active lockers, clean before soiled before the rest."""
    wearer = get_wearer(db, wearer_code)
    return db.query(
        _SELECT + " WHERE la.wearer_id = ? AND la.status = 'active'"
        " ORDER BY l.compartment_kind, l.code",
        (wearer["id"],),
    )


def unassigned_wearers(
    db: Database, customer_code: str, site_code: str, compartment_kind: str
) -> list[Row]:
    """Active wearers at a site with no locker of the stated kind.

    This is the wardrobe gap report: who has nowhere clean to put
    tomorrow's uniform, or nowhere soiled to leave today's.
    """
    kind = v.require_choice(
        compartment_kind, ("clean", "soiled", "personal", "mixed"), "compartment kind"
    )
    site = w.active_site(db, customer_code, site_code)
    return db.query(
        "SELECT wr.code AS wearer_code, wr.name, wr.department FROM wearers wr"
        " WHERE wr.customer_id = ? AND wr.site_id = ? AND wr.status = 'active'"
        " AND NOT EXISTS ("
        "   SELECT 1 FROM locker_assignments la"
        "   JOIN lockers l ON l.id = la.locker_id"
        "   JOIN locker_banks b ON b.id = l.bank_id"
        "   WHERE la.wearer_id = wr.id AND la.status = 'active'"
        "   AND l.compartment_kind = ? AND b.site_id = ?)"
        " ORDER BY wr.code",
        (site["customer_id"], site["id"], kind, site["id"]),
    )
