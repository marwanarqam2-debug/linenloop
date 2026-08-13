"""Uniform and kit fitting sessions for intake cohorts.

Every September an intake cohort must be measured before uniform
and kit can be issued in sizes that fit, and a fitting room seats
a fixed number per session. A session is one cohort, one day, one
capacity; bookings are counted against that capacity and refused
beyond it, because an overbooked session is a queue of students
nobody measured. Booking is dated -- a seat booked after the
session ran is a record of something that did not happen -- and
completion records how many of the booked actually attended, the
no-show rate being the number that sizes next year's sessions.
Attendance may not exceed bookings: walk-ins are booked first or
they are not counted, so the rate stays honest. A cancelled
session keeps its bookings as the record of demand that was
turned away, and peak planning reads both.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.campus_common import party_code, require_count
from linenloop.campus_institutions import get_institution
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, stamp

FITTING_STATUSES = ("scheduled", "completed", "cancelled")
_FITTING_SELECT = (
    "SELECT x.*, i.code AS institution_code FROM campus_fittings x"
    " JOIN campus_institutions i ON i.id = x.institution_id"
)


def _decorate(fitting: Row) -> Row:
    fitting["seats_left"] = int(fitting["capacity"]) - int(fitting["booked"])
    fitting["attendance_bps"] = ratio_bps(int(fitting["attended"]), int(fitting["booked"]))
    return fitting


@mutation
def add_fitting(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    cohort: str,
    session_on: str,
    capacity: int,
) -> Row:
    """Schedule a fitting session for one intake cohort."""
    institution = get_institution(db, institution_code)
    day = v.parse_date(session_on, "session date")
    create_coded(
        db,
        actor,
        "campus_fittings",
        "campus_fitting",
        "fitting session",
        {
            "code": v.require_code(code, "fitting code"),
            "institution_id": institution["id"],
            "cohort": party_code(cohort, "cohort code"),
            "session_on": day.isoformat(),
            "capacity": require_count(capacity, "session capacity", 1, 100_000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_fitting(db, code)


def get_fitting(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _FITTING_SELECT, code, "fitting session"))


def list_fittings(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, FITTING_STATUSES)
    institution_id: int | None = None
    if institution_code:
        institution_id = int(get_institution(db, institution_code)["id"])
    rows = list_select(
        db,
        _FITTING_SELECT,
        "x.session_on, x.code",
        limit,
        ("x.institution_id", institution_id),
        ("x.status", cleaned),
    )
    return [_decorate(row) for row in rows]


@mutation
def book_fitting(db: Database, actor: str, code: str, seats: int, on: str) -> Row:
    """Book seats into a scheduled session, within its capacity.

    The booking date may not pass the session day, and the seats
    must fit what remains; partial booking of a group that does
    not fit is refused whole, so a cohort is never split by a
    silent clamp.
    """
    fitting = get_fitting(db, code)
    if fitting["status"] != "scheduled":
        raise StateError(f"fitting {code} is {fitting['status']}; booking is closed")
    day = v.parse_date(on, "booking date")
    if day.isoformat() > str(fitting["session_on"]):
        raise ValidationError(
            f"fitting {code} runs {fitting['session_on']}; it cannot be booked on {on}"
        )
    wanted = require_count(seats, "seats to book", 1, 100_000)
    if int(fitting["booked"]) + wanted > int(fitting["capacity"]):
        raise ConflictError(
            f"fitting {code} has {fitting['seats_left']} seat(s) left;"
            f" booking {wanted} would overfill it"
        )
    booked = int(fitting["booked"]) + wanted
    db.execute("UPDATE campus_fittings SET booked = ? WHERE id = ?", (booked, fitting["id"]))
    audit_row(
        db,
        actor,
        "campus_fitting.book",
        "campus_fitting",
        int(fitting["id"]),
        {"code": code, "seats": wanted, "booked": booked},
    )
    return get_fitting(db, code)


@mutation
def move_fitting(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str = "",
    attended: int | None = None,
) -> Row:
    """Complete a session with its attendance, or cancel it.

    Completion is dated on or after the session and states the
    attended count explicitly -- defaulting it to the booked count
    would fabricate a perfect attendance rate. Cancellation needs
    no date and keeps the bookings as turned-away demand.
    """
    fitting = get_fitting(db, code)
    target = v.require_choice(status, FITTING_STATUSES, "status")
    if fitting["status"] != "scheduled" or target == "scheduled":
        raise StateError(f"fitting {code} is {fitting['status']}; it cannot move to {target}")
    if target == "completed":
        if attended is None:
            raise ValidationError("completing a fitting needs the attended count")
        present = require_count(attended, "attended count", 0, int(fitting["booked"]))
        day = v.parse_date(on, "completion date")
        if day.isoformat() < str(fitting["session_on"]):
            raise ValidationError(
                f"fitting {code} runs {fitting['session_on']}; it cannot complete on {on}"
            )
        db.execute(
            "UPDATE campus_fittings SET status = 'completed', attended = ?,"
            " completed_on = ? WHERE id = ?",
            (present, day.isoformat(), fitting["id"]),
        )
        detail: dict[str, object] = {
            "code": code,
            "attended": present,
            "booked": fitting["booked"],
        }
    else:
        db.execute(
            "UPDATE campus_fittings SET status = 'cancelled' WHERE id = ?",
            (fitting["id"],),
        )
        detail = {"code": code, "booked": fitting["booked"]}
    audit_row(
        db,
        actor,
        f"campus_fitting.{target}",
        "campus_fitting",
        int(fitting["id"]),
        detail,
    )
    return get_fitting(db, code)
