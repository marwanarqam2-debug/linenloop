"""Halls of residence and their bed-linen programmes.

A hall is where the linen physically is: bed capacity, the beds
actually occupied, and a programme -- how often each occupied bed
is changed each week and what spare ratio is held over occupancy
for sets in the wash, in transit and awaiting repair. Par level is
derived, never typed: occupied beds scaled by the spare ratio and
rounded up, recomputed on every occupancy or programme change and
stored, so the stock a hall was held to on a given day remains
provable after students move. Occupancy can never exceed capacity
and a hall cannot close or go into refurbishment with students
still in it; those are the two refusals that keep a hall honest.
Weekly washes -- occupied beds times changes per week -- is the
load the laundry actually feels, reported beside par so a hall
that looks small in beds but changes daily is not under-served.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.campus_common import occupancy_bps, par_sets, require_bps, require_count
from linenloop.campus_institutions import get_institution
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

HALL_STATUSES = ("open", "refurbishing", "closed")
_HALL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("refurbishing", "closed"),
    "refurbishing": ("open", "closed"),
    "closed": ("open",),
}
_HALL_SELECT = (
    "SELECT x.*, i.code AS institution_code FROM campus_halls x"
    " JOIN campus_institutions i ON i.id = x.institution_id"
)


def _decorate(hall: Row) -> Row:
    hall["occupancy_bps"] = occupancy_bps(int(hall["occupied_beds"]), int(hall["bed_capacity"]))
    hall["weekly_washes"] = int(hall["occupied_beds"]) * int(hall["changes_per_week"])
    hall["free_beds"] = int(hall["bed_capacity"]) - int(hall["occupied_beds"])
    return hall


@mutation
def add_hall(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    name: str,
    bed_capacity: int,
    occupied_beds: int = 0,
    spare_bps: int = 1000,
    changes_per_week: int = 1,
) -> Row:
    """Open a hall with its bed-linen programme stated up front.

    Spare ratio and change frequency are programme decisions, so
    they are required inputs with defaults an operator can see, not
    constants buried in the par calculation.
    """
    institution = get_institution(db, institution_code)
    capacity = require_count(bed_capacity, "bed capacity", 1, 100_000)
    occupied = require_count(occupied_beds, "occupied beds", 0, capacity)
    spare = require_bps(spare_bps, "spare basis points")
    changes = require_count(changes_per_week, "changes per week", 1, 14)
    create_coded(
        db,
        actor,
        "campus_halls",
        "campus_hall",
        "hall",
        {
            "code": v.require_code(code, "hall code"),
            "institution_id": institution["id"],
            "name": v.require_text(name, "hall name"),
            "bed_capacity": capacity,
            "occupied_beds": occupied,
            "spare_bps": spare,
            "changes_per_week": changes,
            "par_sets": par_sets(occupied, spare),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_hall(db, code)


def get_hall(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _HALL_SELECT, code, "hall"))


def list_halls(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, HALL_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    rows = list_select(
        db,
        _HALL_SELECT,
        "x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )
    return [_decorate(row) for row in rows]


def hall_detail(db: Database, code: str) -> Row:
    """One hall with its upcoming waves and held lost property."""
    hall = get_hall(db, code)
    hall["waves"] = db.query(
        "SELECT w.code, w.kind, w.starts_on, w.ends_on, w.beds,"
        " w.daily_load_beds, w.status, t.code AS term_code"
        " FROM campus_waves w JOIN campus_terms t ON t.id = w.term_id"
        " WHERE w.hall_id = ? ORDER BY w.starts_on, w.code",
        (hall["id"],),
    )
    held = db.query_one(
        "SELECT COUNT(*) AS n FROM campus_lost_property WHERE hall_id = ? AND status = 'held'",
        (hall["id"],),
    )
    hall["held_lost_property"] = int(held["n"]) if held else 0
    return hall


@mutation
def set_occupancy(db: Database, actor: str, code: str, occupied_beds: int) -> Row:
    """Record the beds actually occupied; par follows occupancy.

    A closed or refurbishing hall holds nobody, so occupancy there
    is refused rather than stored as a number nobody can act on.
    """
    hall = get_hall(db, code)
    if hall["status"] != "open":
        raise StateError(f"hall {code} is {hall['status']}; occupancy needs an open hall")
    occupied = require_count(occupied_beds, "occupied beds", 0, int(hall["bed_capacity"]))
    par = par_sets(occupied, int(hall["spare_bps"]))
    db.execute(
        "UPDATE campus_halls SET occupied_beds = ?, par_sets = ? WHERE id = ?",
        (occupied, par, hall["id"]),
    )
    audit_row(
        db,
        actor,
        "campus_hall.occupancy",
        "campus_hall",
        int(hall["id"]),
        {"code": code, "occupied_beds": occupied, "par_sets": par},
    )
    return get_hall(db, code)


@mutation
def set_programme(
    db: Database, actor: str, code: str, spare_bps: int, changes_per_week: int
) -> Row:
    """Restate a hall's spare ratio and change frequency; par follows."""
    hall = get_hall(db, code)
    spare = require_bps(spare_bps, "spare basis points")
    changes = require_count(changes_per_week, "changes per week", 1, 14)
    par = par_sets(int(hall["occupied_beds"]), spare)
    db.execute(
        "UPDATE campus_halls SET spare_bps = ?, changes_per_week = ?, par_sets = ? WHERE id = ?",
        (spare, changes, par, hall["id"]),
    )
    audit_row(
        db,
        actor,
        "campus_hall.programme",
        "campus_hall",
        int(hall["id"]),
        {"code": code, "spare_bps": spare, "changes_per_week": changes, "par_sets": par},
    )
    return get_hall(db, code)


@mutation
def set_hall_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Refurbish, close or reopen a hall, empty before it shuts.

    Reopening lands at zero occupancy by construction -- the hall
    was emptied to shut -- so par is recomputed to zero rather than
    resurrecting the stock of a previous intake.
    """
    hall = get_hall(db, code)
    target = v.require_choice(status, HALL_STATUSES, "status")
    if target in ("refurbishing", "closed") and int(hall["occupied_beds"]) > 0:
        raise ConflictError(
            f"hall {code} still holds {hall['occupied_beds']} occupied bed(s);"
            " empty it before it shuts"
        )
    move_status(db, actor, "campus_halls", "campus_hall", "hall", hall, target, _HALL_TRANSITIONS)
    return get_hall(db, code)
