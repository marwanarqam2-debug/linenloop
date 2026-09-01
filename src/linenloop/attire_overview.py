"""Attire readiness digest: what the counter asks each morning.

Counts the rail (available, hired, cleaning, repair, poor
condition), the book (reservations awaiting deposit, confirmed
hires starting inside the window, dispatched hires already late),
the money (deposits outstanding, extra due uncollected, member
credits outstanding), the fitting diary and tailoring queue, and
the cleaning turnaround. ``ready`` is false exactly when something
can hurt a customer today or has already been forgotten: a late
return still out, cleaning overdue (the next hire's buffer is
being eaten), an alteration past due, a confirmed hire starting
inside the window whose ensemble is incomplete, or an undecided
damage assessment blocking settlement. Draft ensembles and
unmeasured wearers are merely unfinished and never block.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.attire_alterations import overdue_alterations
from linenloop.attire_cleaning import cleaning_queue
from linenloop.attire_ensembles import completeness
from linenloop.attire_reports import late_report, revenue_report
from linenloop.db import Database, Row


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def _sum(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def attire_overview(db: Database, as_of: str, window_days: int = 7) -> Row:
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    horizon = (day + timedelta(days=window_days)).isoformat()
    late = late_report(db, as_of)
    queue = cleaning_queue(db, as_of)
    overdue_cleaning = [job for job in queue if job["overdue"]]
    overdue_tailoring = overdue_alterations(db, as_of)
    # Confirmed ensemble hires starting in the window must be
    # complete now, while there is still time to chase a piece.
    upcoming_ensembles = db.query(
        "SELECT b.code AS booking_code, e.code AS ensemble_code"
        " FROM attire_bookings b JOIN attire_ensembles e ON e.id = b.ensemble_id"
        " WHERE b.status = 'confirmed' AND b.starts_on BETWEEN ? AND ?"
        " ORDER BY b.starts_on, b.code",
        (day.isoformat(), horizon),
    )
    incomplete = [
        str(row["booking_code"])
        for row in upcoming_ensembles
        if not completeness(db, str(row["ensemble_code"]))["complete"]
    ]
    undecided_damage = _count(
        db, "SELECT COUNT(*) AS n FROM attire_damage WHERE status = 'assessed'"
    )
    money = revenue_report(db, day.isoformat(), day.isoformat())
    return {
        "as_of": day.isoformat(),
        "window_days": window_days,
        "garments_available": _count(
            db, "SELECT COUNT(*) AS n FROM attire_garments WHERE status = 'available'"
        ),
        "garments_hired": _count(
            db, "SELECT COUNT(*) AS n FROM attire_garments WHERE status = 'hired'"
        ),
        "garments_cleaning": _count(
            db, "SELECT COUNT(*) AS n FROM attire_garments WHERE status = 'cleaning'"
        ),
        "garments_repair": _count(
            db, "SELECT COUNT(*) AS n FROM attire_garments WHERE status = 'repair'"
        ),
        "garments_poor_condition": _count(
            db,
            "SELECT COUNT(*) AS n FROM attire_garments"
            " WHERE condition_grade = 'poor' AND status <> 'retired'",
        ),
        "active_ensembles": _count(
            db, "SELECT COUNT(*) AS n FROM attire_ensembles WHERE status = 'active'"
        ),
        "draft_ensembles": _count(
            db, "SELECT COUNT(*) AS n FROM attire_ensembles WHERE status = 'draft'"
        ),
        "reserved_bookings": _count(
            db, "SELECT COUNT(*) AS n FROM attire_bookings WHERE status = 'reserved'"
        ),
        "confirmed_starting_in_window": _count(
            db,
            "SELECT COUNT(*) AS n FROM attire_bookings WHERE status = 'confirmed'"
            " AND starts_on BETWEEN ? AND ?",
            (day.isoformat(), horizon),
        ),
        "dispatched_bookings": _count(
            db, "SELECT COUNT(*) AS n FROM attire_bookings WHERE status = 'dispatched'"
        ),
        "late_returns": len(late),
        "accrued_late_fee_cents": sum(int(row["accrued_late_fee_cents"]) for row in late),
        "incomplete_upcoming_ensembles": incomplete,
        "undecided_damage": undecided_damage,
        "cleaning_queue": len(queue),
        "cleaning_overdue": len(overdue_cleaning),
        "alterations_overdue": len(overdue_tailoring),
        "fittings_booked_in_window": _count(
            db,
            "SELECT COUNT(*) AS n FROM attire_fittings WHERE status = 'booked'"
            " AND on_date BETWEEN ? AND ?",
            (day.isoformat(), horizon),
        ),
        "alterations_ready_awaiting_collection": _count(
            db, "SELECT COUNT(*) AS n FROM attire_alterations WHERE status = 'ready'"
        ),
        "members_expiring_in_window": _count(
            db,
            "SELECT COUNT(*) AS n FROM attire_members WHERE status = 'active'"
            " AND expires_on BETWEEN ? AND ?",
            (day.isoformat(), horizon),
        ),
        "active_seasons": _count(
            db,
            "SELECT COUNT(*) AS n FROM attire_seasons WHERE status = 'active'"
            " AND starts_on <= ? AND ends_on >= ?",
            (day.isoformat(), day.isoformat()),
        ),
        "active_members": _count(
            db, "SELECT COUNT(*) AS n FROM attire_members WHERE status = 'active'"
        ),
        "deposits_outstanding_cents": money["deposits_outstanding_cents"],
        "member_credits_outstanding_cents": money["member_credits_outstanding_cents"],
        "extra_due_cents": _sum(
            db,
            "SELECT COALESCE(SUM(extra_due_cents), 0) AS total FROM attire_bookings"
            " WHERE status = 'settled'",
        ),
        "ready_blockers": (
            (["late_returns"] if late else [])
            + (["cleaning_overdue"] if overdue_cleaning else [])
            + (["alterations_overdue"] if overdue_tailoring else [])
            + (["incomplete_ensembles"] if incomplete else [])
            + (["undecided_damage"] if undecided_damage else [])
        ),
        "ready": (
            not late
            and not overdue_cleaning
            and not overdue_tailoring
            and not incomplete
            and undecided_damage == 0
        ),
    }
