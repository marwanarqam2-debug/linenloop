"""Term-time changeover waves: arrival and departure linen.

Twice a term every hall turns over at once: beds are made for an
arriving intake and stripped for a departing one, and the crew that
does it is shared across the institution. A wave is one hall's
share of that work over explicit days, its beds spread into a
daily load the crew capacity is checked against -- planned and
confirmed waves overlapping on any day may not together ask the
crew for more beds than it can turn. Kind binds the wave to its
place in the term: arrival waves finish by the first teaching day,
departure waves start no earlier than the last, midterm waves sit
inside teaching, and every wave fits the term's arrival-to-
departure window. Confirmation is a second-person act, because the
person who planned a wave is the last person who should certify
the crew can staff it; completion records the day the beds were
actually turned, which may not precede the wave itself.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.campus_common import WAVE_KINDS, daily_load, require_count, require_within
from linenloop.campus_halls import get_hall
from linenloop.campus_institutions import get_term
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)

WAVE_STATUSES = ("planned", "confirmed", "completed", "cancelled")
_WAVE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_WAVE_SELECT = (
    "SELECT x.*, t.code AS term_code, h.code AS hall_code,"
    " i.code AS institution_code FROM campus_waves x"
    " JOIN campus_terms t ON t.id = x.term_id"
    " JOIN campus_halls h ON h.id = x.hall_id"
    " JOIN campus_institutions i ON i.id = t.institution_id"
)


def _check_kind_window(kind: str, starts: date, ends: date, term: Row) -> None:
    """Bind a wave kind to its place in the term calendar."""
    arrival = date.fromisoformat(str(term["arrival_on"]))
    departure = date.fromisoformat(str(term["departure_on"]))
    teaching_start = date.fromisoformat(str(term["starts_on"]))
    teaching_end = date.fromisoformat(str(term["ends_on"]))
    require_within(starts, arrival, departure, "wave start date", "the term window")
    require_within(ends, arrival, departure, "wave end date", "the term window")
    if kind == "arrival" and ends > teaching_start:
        raise ValidationError(
            f"arrival wave must finish by the first teaching day {term['starts_on']}"
        )
    if kind == "departure" and starts < teaching_end:
        raise ValidationError(
            f"departure wave must start no earlier than the last teaching day {term['ends_on']}"
        )
    if kind == "midterm" and (starts < teaching_start or ends > teaching_end):
        raise ValidationError("midterm wave must sit inside the teaching dates")


def _check_crew(
    db: Database, institution_id: int, crew: int, starts: date, ends: date, load: int
) -> None:
    """Refuse a wave that overbooks the shared crew on any day.

    Overlapping planned and confirmed waves at the institution --
    every hall, since the crew is one crew -- already commit their
    daily loads; the new wave's load must fit what remains on the
    worst overlapping day, not merely on average.
    """
    rows = db.query(
        "SELECT w.code, w.starts_on, w.ends_on, w.daily_load_beds"
        " FROM campus_waves w JOIN campus_terms t ON t.id = w.term_id"
        " WHERE t.institution_id = ? AND w.status IN ('planned', 'confirmed')"
        " AND w.starts_on <= ? AND w.ends_on >= ?",
        (institution_id, ends.isoformat(), starts.isoformat()),
    )
    committed = sum(int(row["daily_load_beds"]) for row in rows)
    if committed + load > crew:
        codes = ", ".join(str(row["code"]) for row in rows)
        raise ConflictError(
            f"crew capacity {crew} beds/day is overbooked: overlapping wave(s)"
            f" {codes} already commit {committed} beds/day and this wave"
            f" needs {load} more"
        )


@mutation
def add_wave(
    db: Database,
    actor: str,
    code: str,
    term_code: str,
    hall_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    beds: int,
) -> Row:
    """Plan one hall's changeover wave inside a term.

    Beds may not exceed the hall's capacity -- a wave cannot turn
    beds the hall does not have -- and the hall must belong to the
    term's institution, since crew and calendar are the
    institution's to give.
    """
    term = get_term(db, term_code)
    hall = get_hall(db, hall_code)
    if int(hall["institution_id"]) != int(term["institution_id"]):
        raise ConflictError(f"hall {hall_code} does not belong to term {term_code}'s institution")
    if term["status"] == "closed":
        raise StateError(f"term {term_code} is closed; no new waves")
    cleaned_kind = v.require_choice(kind, WAVE_KINDS, "wave kind")
    starts = v.parse_date(starts_on, "wave start date")
    ends = v.parse_date(ends_on, "wave end date")
    turned = require_count(beds, "wave beds", 1, int(hall["bed_capacity"]))
    _check_kind_window(cleaned_kind, starts, ends, term)
    load = daily_load(turned, starts, ends)
    institution = db.query_one(
        "SELECT crew_beds_per_day FROM campus_institutions WHERE id = ?",
        (term["institution_id"],),
    )
    crew = int(institution["crew_beds_per_day"]) if institution else 0
    _check_crew(db, int(term["institution_id"]), crew, starts, ends, load)
    create_coded(
        db,
        actor,
        "campus_waves",
        "campus_wave",
        "wave",
        {
            "code": v.require_code(code, "wave code"),
            "term_id": term["id"],
            "hall_id": hall["id"],
            "kind": cleaned_kind,
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "beds": turned,
            "daily_load_beds": load,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_wave(db, code)


def get_wave(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _WAVE_SELECT, code, "wave")


def list_waves(
    db: Database,
    term_code: str | None = None,
    hall_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, WAVE_STATUSES)
    term_id = int(get_term(db, term_code)["id"]) if term_code else None
    hall_id = int(get_hall(db, hall_code)["id"]) if hall_code else None
    return list_select(
        db,
        _WAVE_SELECT,
        "x.starts_on, x.code",
        limit,
        ("x.term_id", term_id),
        ("x.hall_id", hall_id),
        ("x.status", cleaned),
    )


@mutation
def move_wave(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Confirm, complete or cancel a wave, each act dated.

    Confirmation needs a second person and a date no later than the
    wave's first day -- confirming work already under way certifies
    nothing. Completion needs its actual day, never before the wave
    starts. Cancellation is the one undated act: it asserts only
    that the work will not happen, and frees the crew at once.
    """
    wave = get_wave(db, code)
    target = v.require_choice(status, WAVE_STATUSES, "status")
    extra: dict[str, object] = {}
    if target == "confirmed":
        require_second_person(actor, str(wave["created_by"]), f"wave {code} confirmation")
        day = v.parse_date(on, "confirmation date")
        if day.isoformat() > str(wave["starts_on"]):
            raise ValidationError(
                f"wave {code} starts {wave['starts_on']}; confirmation on {on} is too late"
            )
        extra = {"confirmed_by": actor, "confirmed_on": day.isoformat()}
    elif target == "completed":
        day = v.parse_date(on, "completion date")
        if day.isoformat() < str(wave["starts_on"]):
            raise ValidationError(
                f"wave {code} starts {wave['starts_on']}; it cannot complete on {on}"
            )
        extra = {"completed_on": day.isoformat()}
    move_status(
        db,
        actor,
        "campus_waves",
        "campus_wave",
        "wave",
        wave,
        target,
        _WAVE_TRANSITIONS,
        extra=extra,
    )
    if target == "cancelled":
        audit_row(
            db,
            actor,
            "campus_wave.cancel",
            "campus_wave",
            int(wave["id"]),
            {"code": code, "freed_daily_load_beds": wave["daily_load_beds"]},
        )
    return get_wave(db, code)
