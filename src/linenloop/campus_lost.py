"""Lost property on campus: held, claimed, or lawfully disposed.

Kit, uniform and bedding turn up in halls and changing rooms every
week. An item is logged where it was found with a claim window;
the deadline is computed and stored, because the day disposal
becomes lawful must be provable long after the finder has moved
on. Claiming is dated and named, and a claim after the deadline is
refused -- the item by then belongs to the disposal process, and
handing it over anyway would make the deadline meaningless.
Disposal, whether destruction or donation, is lawful only the day
after the deadline and needs a second person against whoever
logged the item, since the person holding property should not be
the person who certifies it unclaimed. Held items past their
deadline are the operator's overdue list: still claimable in fact
until disposed, but already a decision somebody is avoiding.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.campus_common import LOST_KINDS, claim_deadline, party_code, require_count
from linenloop.campus_halls import get_hall
from linenloop.campus_institutions import get_institution
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)

LOST_STATUSES = ("held", "claimed", "disposed", "donated")
DISPOSAL_OUTCOMES = ("disposed", "donated")
_LOST_SELECT = (
    "SELECT x.*, i.code AS institution_code, h.code AS hall_code"
    " FROM campus_lost_property x"
    " JOIN campus_institutions i ON i.id = x.institution_id"
    " LEFT JOIN campus_halls h ON h.id = x.hall_id"
)


@mutation
def add_lost(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    kind: str,
    description: str,
    found_on: str,
    window_days: int = 30,
    hall_code: str = "",
) -> Row:
    """Log a found item and compute its claim deadline.

    The hall, when named, must belong to the institution: property
    logged against another institution's hall would be claimed
    from the wrong desk.
    """
    institution = get_institution(db, institution_code)
    hall_id: int | None = None
    if hall_code:
        hall = get_hall(db, hall_code)
        if int(hall["institution_id"]) != int(institution["id"]):
            raise ConflictError(
                f"hall {hall_code} does not belong to institution {institution_code}"
            )
        hall_id = int(hall["id"])
    found = v.parse_date(found_on, "found date")
    window = require_count(window_days, "claim window days", 1, 365)
    create_coded(
        db,
        actor,
        "campus_lost_property",
        "campus_lost_property",
        "lost property item",
        {
            "code": v.require_code(code, "lost property code"),
            "institution_id": institution["id"],
            "hall_id": hall_id,
            "kind": v.require_choice(kind, LOST_KINDS, "item kind"),
            "description": v.require_text(description, "item description", 500),
            "found_on": found.isoformat(),
            "claim_deadline_on": claim_deadline(found, window).isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_lost(db, code)


def get_lost(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LOST_SELECT, code, "lost property item")


def list_lost(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LOST_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    return list_select(
        db,
        _LOST_SELECT,
        "x.claim_deadline_on, x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )


def overdue_lost(db: Database, as_of: str) -> list[Row]:
    """Held items whose claim deadline has passed, oldest first."""
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        "SELECT x.code, x.kind, x.description, x.found_on,"
        " x.claim_deadline_on, i.code AS institution_code, h.code AS hall_code"
        " FROM campus_lost_property x"
        " JOIN campus_institutions i ON i.id = x.institution_id"
        " LEFT JOIN campus_halls h ON h.id = x.hall_id"
        " WHERE x.status = 'held' AND x.claim_deadline_on < ?"
        " ORDER BY x.claim_deadline_on, x.code",
        (day.isoformat(),),
    )
    for row in rows:
        row["days_overdue"] = (day - date.fromisoformat(str(row["claim_deadline_on"]))).days
    return rows


@mutation
def claim_lost(db: Database, actor: str, code: str, claimant_code: str, on: str) -> Row:
    """Hand a held item to its named claimant within the window."""
    item = get_lost(db, code)
    if item["status"] != "held":
        raise StateError(f"lost property {code} is {item['status']}; it cannot be claimed")
    day = v.parse_date(on, "claim date")
    if day.isoformat() < str(item["found_on"]):
        raise ValidationError(
            f"lost property {code} was found {item['found_on']}; it cannot be claimed on {on}"
        )
    if day.isoformat() > str(item["claim_deadline_on"]):
        raise ConflictError(
            f"lost property {code} claim window closed {item['claim_deadline_on']};"
            f" a claim on {on} is too late"
        )
    claimant = party_code(claimant_code, "claimant code")
    db.execute(
        "UPDATE campus_lost_property SET status = 'claimed', claimed_by = ?,"
        " claimed_on = ? WHERE id = ?",
        (claimant, day.isoformat(), item["id"]),
    )
    audit_row(
        db,
        actor,
        "campus_lost_property.claim",
        "campus_lost_property",
        int(item["id"]),
        {"code": code, "claimed_by": claimant, "claimed_on": day.isoformat()},
    )
    return get_lost(db, code)


@mutation
def dispose_lost(db: Database, actor: str, code: str, outcome: str, on: str) -> Row:
    """Dispose of or donate an unclaimed item after its deadline.

    Second-person against the finder, and strictly after the claim
    deadline: on the deadline day itself the owner may still walk
    in, so that day disposal would be taking their property.
    """
    item = get_lost(db, code)
    cleaned = v.require_choice(outcome, DISPOSAL_OUTCOMES, "disposal outcome")
    if item["status"] != "held":
        raise StateError(f"lost property {code} is {item['status']}; nothing to dispose of")
    require_second_person(actor, str(item["created_by"]), f"lost property {code} disposal")
    day = v.parse_date(on, "disposal date")
    if day.isoformat() <= str(item["claim_deadline_on"]):
        raise ConflictError(
            f"lost property {code} may be claimed until {item['claim_deadline_on']};"
            f" disposal on {on} is too early"
        )
    db.execute(
        "UPDATE campus_lost_property SET status = ?, disposed_on = ?,"
        " disposal_outcome = ? WHERE id = ?",
        (cleaned, day.isoformat(), cleaned, item["id"]),
    )
    audit_row(
        db,
        actor,
        "campus_lost_property.dispose",
        "campus_lost_property",
        int(item["id"]),
        {"code": code, "outcome": cleaned, "disposed_on": day.isoformat()},
    )
    return get_lost(db, code)
