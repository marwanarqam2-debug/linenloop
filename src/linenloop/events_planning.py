"""Forward-looking events planning: exposure, forecasts, collisions.

The operational modules answer what happened; these answer what
is about to hurt. Deposit exposure ages every cent still held and
names the bookings whose money should already have moved.
The towel forecast walks a peak profile across a stated horizon
so a gym sees which days its par stock fails. Window conflicts
re-checks a venue's promised bays across a period -- the domain
refuses to create these collisions, so any row here is drift an
operator must clear, reported rather than hidden.
"""

from __future__ import annotations

from datetime import timedelta
from typing import cast

from linenloop import validation as v
from linenloop.db import Database
from linenloop.events_common import moment_text, require_span
from linenloop.events_towels import towel_depth
from linenloop.events_venues import get_venue


def deposit_exposure(db: Database, as_of: str) -> dict[str, object]:
    """Every held deposit cent, aged, with overdue releases named.

    A deposit is overdue for resolution when its booking is
    collected, settled or cancelled and money is still held: the
    event is over and the customer's money should have moved.
    Age is measured from the earliest hold movement still
    contributing, stated per booking.
    """
    day = v.parse_date(as_of, "as of")
    rows = db.query(
        "SELECT b.code AS booking_code, b.status, b.deposit_required_cents,"
        " b.deposit_held_cents, b.deposit_released_cents,"
        " b.deposit_forfeited_cents, v.code AS venue_code,"
        " cu.code AS customer_code,"
        " (SELECT MIN(m.on_date) FROM events_deposit_movements m"
        "  WHERE m.booking_id = b.id AND m.kind = 'hold') AS first_hold_on"
        " FROM events_bookings b JOIN events_venues v ON v.id = b.venue_id"
        " JOIN customers cu ON cu.id = b.customer_id"
        " WHERE b.deposit_held_cents > 0 ORDER BY b.code"
    )
    bookings: list[dict[str, object]] = []
    overdue: list[dict[str, object]] = []
    total_held = 0
    for row in rows:
        held = int(row["deposit_held_cents"])
        total_held += held
        first_hold = str(row["first_hold_on"] or "")
        age_days = (day - v.parse_date(first_hold, "first hold")).days if first_hold else 0
        entry: dict[str, object] = {
            "booking_code": row["booking_code"],
            "booking_status": row["status"],
            "venue_code": row["venue_code"],
            "customer_code": row["customer_code"],
            "deposit_required_cents": row["deposit_required_cents"],
            "deposit_held_cents": held,
            "first_hold_on": first_hold,
            "age_days": age_days,
        }
        bookings.append(entry)
        if row["status"] in ("collected", "settled", "cancelled"):
            overdue.append(entry)
    by_status: dict[str, int] = {}
    for entry in bookings:
        status = str(entry["booking_status"])
        by_status[status] = by_status.get(status, 0) + cast("int", entry["deposit_held_cents"])
    return {
        "as_of": day.isoformat(),
        "bookings_holding": len(bookings),
        "total_held_cents": total_held,
        "held_by_status_cents": by_status,
        "bookings": bookings,
        "overdue": overdue,
        "overdue_held_cents": sum(cast("int", entry["deposit_held_cents"]) for entry in overdue),
        "has_overdue": bool(overdue),
    }


def towel_forecast(db: Database, profile_code: str, from_date: str, days: int) -> dict[str, object]:
    """Required towel depth per day across a horizon, peak-aware.

    Each day re-bases membership on the latest snapshot on or
    before that day, exactly as the single-day depth leaf does, so
    the forecast and the leaf can never disagree. The summary
    names the worst day and how many days par stock fails.
    """
    start = v.parse_date(from_date, "from")
    days = v.require_strict_int(days, "days", 1, 92)
    horizon: list[dict[str, object]] = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        depth = towel_depth(db, profile_code, day.isoformat())
        horizon.append(
            {
                "on_date": depth["on_date"],
                "weekday": depth["weekday"],
                "is_peak_day": depth["is_peak_day"],
                "members": depth["members"],
                "planned_daily_demand": depth["planned_daily_demand"],
                "required_depth": depth["required_depth"],
                "shortfall": depth["shortfall"],
            }
        )
    worst = max(horizon, key=lambda entry: cast("int", entry["required_depth"]))
    shortfall_days = [entry for entry in horizon if cast("int", entry["shortfall"]) > 0]
    return {
        "profile_code": profile_code,
        "from_date": start.isoformat(),
        "days": days,
        "horizon": horizon,
        "peak_required_depth": worst["required_depth"],
        "peak_on_date": worst["on_date"],
        "shortfall_days": len(shortfall_days),
        "first_shortfall_on": shortfall_days[0]["on_date"] if shortfall_days else "",
        "has_shortfall": bool(shortfall_days),
    }


def window_conflicts(
    db: Database, venue_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Promised windows colliding with bays or live events in a period.

    Planning refuses both collisions, so a clean venue reports
    none; rows here mean state drifted around the domain. Bay
    collisions are counted at each window's start: more promised
    windows covering that minute than the venue has bays.
    """
    venue = get_venue(db, venue_code)
    start, end = require_span(period_start, period_end, "period")
    windows = db.query(
        "SELECT w.code, w.kind, w.window_start, w.window_end, w.status,"
        " b.code AS booking_code FROM events_windows w"
        " JOIN events_bookings b ON b.id = w.booking_id"
        " WHERE b.venue_id = ? AND w.status IN ('planned','confirmed')"
        " AND w.window_start < ? AND ? < w.window_end"
        " ORDER BY w.window_start, w.code",
        (venue["id"], moment_text(end), moment_text(start)),
    )
    bays = int(venue["loading_bays"])
    bay_collisions: list[dict[str, object]] = []
    for window in windows:
        covering = [
            other["code"]
            for other in windows
            if other["window_start"] <= window["window_start"] < other["window_end"]
        ]
        if len(covering) > bays:
            bay_collisions.append(
                {
                    "at": window["window_start"],
                    "promised": len(covering),
                    "loading_bays": bays,
                    "windows": covering,
                }
            )
    during_events = db.query(
        "SELECT w.code AS window_code, e.code AS event_code"
        " FROM events_windows w JOIN events_bookings b ON b.id = w.booking_id"
        " JOIN events_bookings e ON e.venue_id = b.venue_id AND e.id <> b.id"
        " WHERE b.venue_id = ? AND w.status IN ('planned','confirmed')"
        " AND e.status IN ('confirmed','delivered','in_progress','collected')"
        " AND w.window_start < ? AND ? < w.window_end"
        " AND e.starts_at < w.window_end AND w.window_start < e.ends_at"
        " ORDER BY w.window_start, w.code",
        (venue["id"], moment_text(end), moment_text(start)),
    )
    return {
        "venue_code": venue_code,
        "loading_bays": bays,
        "period_start": moment_text(start),
        "period_end": moment_text(end),
        "promised_windows": len(windows),
        "bay_collisions": bay_collisions,
        "windows_during_events": during_events,
        "has_conflicts": bool(bay_collisions or during_events),
    }
