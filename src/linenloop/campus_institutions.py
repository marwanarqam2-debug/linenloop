"""Institutions and their term calendars.

An institution is the tenant of the whole round: a university,
boarding school, day school or sports academy whose halls, teams,
fittings, credit accounts, lost property and charge runs all hang
from it. Its one operating number is the changeover crew capacity
in beds per day, because arrival and departure waves across every
hall draw on the same crew and must be checked together, not hall
by hall. A term calendar bounds that work: arrival opens before
teaching starts, departure closes after it ends, and the whole
window -- arrival to departure -- is what waves must fit inside.
Terms of one institution may not overlap, since a bed cannot be in
two terms at once, and a term moves planned to open to closed with
no way back: reopening a closed term would rewrite the calendar
charges were apportioned against, so a correction is a new term.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.campus_common import (
    INSTITUTION_KINDS,
    MAX_TERM_DAYS,
    require_count,
    require_date_order,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp

TERM_STATUSES = ("planned", "open", "closed")
_TERM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("open", "closed"),
    "open": ("closed",),
    "closed": (),
}
_INSTITUTION_SELECT = "SELECT x.* FROM campus_institutions x"
_TERM_SELECT = (
    "SELECT x.*, i.code AS institution_code, i.kind AS institution_kind"
    " FROM campus_terms x JOIN campus_institutions i ON i.id = x.institution_id"
)


@mutation
def add_institution(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    crew_beds_per_day: int,
    city: str = "",
) -> Row:
    """Register an institution with its daily changeover crew size.

    Crew capacity is beds turned per day across all halls together;
    it is required at registration because a wave planned against an
    unstated crew is a promise nobody staffed.
    """
    create_coded(
        db,
        actor,
        "campus_institutions",
        "campus_institution",
        "institution",
        {
            "code": v.require_code(code, "institution code"),
            "name": v.require_text(name, "institution name"),
            "kind": v.require_choice(kind, INSTITUTION_KINDS, "institution kind"),
            "city": v.optional_text(city, "city", 120),
            "crew_beds_per_day": require_count(crew_beds_per_day, "crew beds per day", 1, 100_000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_institution(db, code)


def get_institution(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _INSTITUTION_SELECT, code, "institution")


def list_institutions(db: Database, kind: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.require_choice(kind, INSTITUTION_KINDS, "institution kind") if kind else None
    v.require_int(limit, "limit", 1, 10000)
    return list_select(db, _INSTITUTION_SELECT, "x.code", limit, ("x.kind", cleaned))


def institution_detail(db: Database, code: str) -> Row:
    """One institution with its terms and estate counts beside it."""
    institution = get_institution(db, code)
    institution["terms"] = db.query(
        "SELECT code, label, starts_on, ends_on, arrival_on, departure_on,"
        " status FROM campus_terms WHERE institution_id = ? ORDER BY starts_on",
        (institution["id"],),
    )
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM campus_halls WHERE institution_id = ?) AS halls,"
        " (SELECT COALESCE(SUM(bed_capacity), 0) FROM campus_halls"
        "   WHERE institution_id = ? AND status = 'open') AS open_bed_capacity,"
        " (SELECT COALESCE(SUM(occupied_beds), 0) FROM campus_halls"
        "   WHERE institution_id = ?) AS occupied_beds,"
        " (SELECT COUNT(*) FROM campus_teams WHERE institution_id = ?"
        "   AND status = 'active') AS active_teams",
        (institution["id"],) * 4,
    )
    if counts:
        institution.update(counts)
    return institution


@mutation
def add_term(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    label: str,
    starts_on: str,
    ends_on: str,
    arrival_on: str,
    departure_on: str,
) -> Row:
    """Add a term whose arrival and departure bound the teaching.

    Arrival must open no later than the first teaching day and
    departure close no earlier than the last, because beds are made
    before students arrive and stripped after they leave; a window
    inside the teaching dates would strand both waves. Overlap with
    a sibling term's full window is refused for the same reason.
    """
    institution = get_institution(db, institution_code)
    starts = v.parse_date(starts_on, "term start date")
    ends = v.parse_date(ends_on, "term end date")
    arrival = v.parse_date(arrival_on, "arrival date")
    departure = v.parse_date(departure_on, "departure date")
    require_date_order(starts, ends, "term start date", "term end date")
    require_date_order(arrival, starts, "arrival date", "term start date")
    require_date_order(ends, departure, "term end date", "departure date")
    if (departure - arrival).days > MAX_TERM_DAYS:
        raise ConflictError(
            f"term window {arrival_on} to {departure_on} exceeds {MAX_TERM_DAYS} days"
        )
    overlap = db.query_one(
        "SELECT code FROM campus_terms WHERE institution_id = ?"
        " AND arrival_on <= ? AND departure_on >= ? ORDER BY code LIMIT 1",
        (institution["id"], departure_on, arrival_on),
    )
    if overlap:
        raise ConflictError(f"term window overlaps {overlap['code']} at {institution_code}")
    create_coded(
        db,
        actor,
        "campus_terms",
        "campus_term",
        "term",
        {
            "code": v.require_code(code, "term code"),
            "institution_id": institution["id"],
            "label": v.require_text(label, "term label"),
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "arrival_on": arrival.isoformat(),
            "departure_on": departure.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_term(db, code)


def get_term(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _TERM_SELECT, code, "term")


def list_terms(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, TERM_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    return list_select(
        db,
        _TERM_SELECT,
        "x.arrival_on, x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )


def term_detail(db: Database, code: str) -> Row:
    """One term with its waves and the beds they turn."""
    term = get_term(db, code)
    term["waves"] = db.query(
        "SELECT w.code, w.kind, w.starts_on, w.ends_on, w.beds,"
        " w.daily_load_beds, w.status, h.code AS hall_code"
        " FROM campus_waves w JOIN campus_halls h ON h.id = w.hall_id"
        " WHERE w.term_id = ? ORDER BY w.starts_on, w.code",
        (term["id"],),
    )
    term["wave_beds"] = sum(
        int(wave["beds"]) for wave in term["waves"] if wave["status"] != "cancelled"
    )
    return term


@mutation
def set_term_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Open a planned term, or close one whose work is finished.

    Closing refuses while waves are still planned or confirmed:
    the calendar cannot shut over changeovers nobody has done.
    """
    term = get_term(db, code)
    target = v.require_choice(status, TERM_STATUSES, "status")
    if target == "closed":
        open_waves = db.query_one(
            "SELECT COUNT(*) AS n FROM campus_waves"
            " WHERE term_id = ? AND status IN ('planned', 'confirmed')",
            (term["id"],),
        )
        if open_waves and int(open_waves["n"]) > 0:
            raise StateError(
                f"term {code} has {open_waves['n']} unfinished wave(s);"
                " complete or cancel them before closing"
            )
    move_status(db, actor, "campus_terms", "campus_term", "term", term, target, _TERM_TRANSITIONS)
    return get_term(db, code)
