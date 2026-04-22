"""Stay reporting: occupancy over a period and the daily digest.

The occupancy report answers the question a property operator
actually asks -- how full were we, and what did the linen earn
-- from the bookings themselves: booked unit-nights are the
exact overlap of each live booking with the period, guest
nights weight them by party size, and term contracts contribute
their resident nights alongside, so a hall and a park read on
the same basis. The overview is the morning digest across every
property: who is in tonight, who arrives and leaves, which
changeovers are due or overdue, and what money is waiting on a
decision. ``ready`` is false exactly when a changeover is
overdue or a damage claim still awaits its first decision --
states that mean an occupant or a charge is being failed, as
opposed to drafts, which are merely unfinished. Dates are
explicit; nothing reads the clock.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.records import sum_query
from linenloop.stay_common import count_rows, ratio_bps
from linenloop.stay_properties import get_property


def _overlap_nights(starts: str, ends_exclusive: date, period_start: date, period_end: date) -> int:
    first = max(date.fromisoformat(starts), period_start)
    last = min(ends_exclusive, period_end + timedelta(days=1))
    return max(0, (last - first).days)


def occupancy_report(db: Database, property_code: str, period_start: str, period_end: str) -> Row:
    """Exact occupancy, guest nights and linen money for a period."""
    prop = get_property(db, property_code)
    start, end = v.parse_period(period_start, period_end)
    days = (end - start).days + 1
    active_units = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM stay_units WHERE property_id = ? AND status = 'active'",
        (prop["id"],),
    )
    bookings = db.query(
        "SELECT b.party_size, b.arrives_on, b.departs_on FROM stay_bookings b"
        " JOIN stay_units u ON u.id = b.unit_id"
        " WHERE u.property_id = ?"
        " AND b.status IN ('reserved', 'checked_in', 'checked_out')"
        " AND b.arrives_on <= ? AND ? < b.departs_on",
        (prop["id"], end.isoformat(), start.isoformat()),
    )
    booked_nights = 0
    guest_nights = 0
    for booking in bookings:
        nights = _overlap_nights(
            str(booking["arrives_on"]),
            date.fromisoformat(str(booking["departs_on"])),
            start,
            end,
        )
        booked_nights += nights
        guest_nights += nights * int(booking["party_size"])
    terms = db.query(
        "SELECT t.starts_on, t.ends_on FROM stay_term_contracts t"
        " JOIN stay_units u ON u.id = t.unit_id"
        " WHERE u.property_id = ?"
        " AND t.status IN ('active', 'completed', 'terminated')"
        " AND t.starts_on <= ? AND ? <= t.ends_on",
        (prop["id"], end.isoformat(), start.isoformat()),
    )
    resident_nights = sum(
        _overlap_nights(
            str(term["starts_on"]),
            date.fromisoformat(str(term["ends_on"])) + timedelta(days=1),
            start,
            end,
        )
        for term in terms
    )
    available = active_units * days
    occupied = booked_nights + resident_nights
    return {
        "property_code": property_code,
        "property_kind": prop["kind"],
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "days": days,
        "active_units": active_units,
        "available_unit_nights": available,
        "booked_unit_nights": booked_nights,
        "resident_nights": resident_nights,
        "occupied_unit_nights": occupied,
        "occupancy_bps": ratio_bps(occupied, available),
        "guest_nights": guest_nights,
        "arrivals": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_bookings b"
            " JOIN stay_units u ON u.id = b.unit_id"
            " WHERE u.property_id = ? AND b.status <> 'cancelled'"
            " AND b.arrives_on >= ? AND b.arrives_on <= ?",
            (prop["id"], start.isoformat(), end.isoformat()),
        ),
        "departures": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_bookings b"
            " JOIN stay_units u ON u.id = b.unit_id"
            " WHERE u.property_id = ? AND b.status <> 'cancelled'"
            " AND b.departs_on >= ? AND b.departs_on <= ?",
            (prop["id"], start.isoformat(), end.isoformat()),
        ),
        "changeovers_completed": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_changeovers c"
            " JOIN stay_units u ON u.id = c.unit_id"
            " WHERE u.property_id = ? AND c.status = 'completed'"
            " AND c.completed_on >= ? AND c.completed_on <= ?",
            (prop["id"], start.isoformat(), end.isoformat()),
        ),
        "changeover_charge_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(c.quoted_charge_cents), 0) AS total"
            " FROM stay_changeovers c JOIN stay_units u ON u.id = c.unit_id"
            " WHERE u.property_id = ? AND c.status = 'completed'"
            " AND c.completed_on >= ? AND c.completed_on <= ?",
            (prop["id"], start.isoformat(), end.isoformat()),
        ),
        "posted_charge_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(total_cents), 0) AS total FROM stay_charge_runs"
            " WHERE property_id = ? AND status = 'posted'"
            " AND period_start >= ? AND period_end <= ?",
            (prop["id"], start.isoformat(), end.isoformat()),
        ),
    }


def stay_overview(db: Database, as_of: str) -> Row:
    """The stay digest for one explicit day; exit 1 when not ready."""
    day = v.parse_date(as_of, "as of date")
    text = day.isoformat()
    overdue = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM stay_changeovers"
        " WHERE status IN ('scheduled', 'in_progress') AND scheduled_on < ?",
        (text,),
    )
    reported_claims = count_rows(
        db, "SELECT COUNT(*) AS n FROM stay_damage_claims WHERE status = 'reported'"
    )
    return {
        "as_of": text,
        "active_properties": count_rows(
            db, "SELECT COUNT(*) AS n FROM stay_properties WHERE status = 'active'"
        ),
        "paused_properties": count_rows(
            db, "SELECT COUNT(*) AS n FROM stay_properties WHERE status = 'paused'"
        ),
        "active_units": count_rows(
            db, "SELECT COUNT(*) AS n FROM stay_units WHERE status = 'active'"
        ),
        "maintenance_units": count_rows(
            db, "SELECT COUNT(*) AS n FROM stay_units WHERE status = 'maintenance'"
        ),
        "occupied_tonight": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_bookings"
            " WHERE status IN ('reserved', 'checked_in')"
            " AND arrives_on <= ? AND ? < departs_on",
            (text, text),
        )
        + count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_term_contracts"
            " WHERE status = 'active' AND starts_on <= ? AND ? <= ends_on",
            (text, text),
        ),
        "arrivals_today": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_bookings WHERE status = 'reserved' AND arrives_on = ?",
            (text,),
        ),
        "departures_today": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_bookings"
            " WHERE status IN ('reserved', 'checked_in') AND departs_on = ?",
            (text,),
        ),
        "changeovers_due_today": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_changeovers"
            " WHERE status IN ('scheduled', 'in_progress') AND scheduled_on = ?",
            (text,),
        ),
        "changeovers_overdue": overdue,
        "active_terms": count_rows(
            db, "SELECT COUNT(*) AS n FROM stay_term_contracts WHERE status = 'active'"
        ),
        "reported_claims": reported_claims,
        "approved_claim_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(total_cents), 0) AS total FROM stay_damage_claims"
            " WHERE status = 'approved'",
            (),
        ),
        "draft_charge_runs": count_rows(
            db, "SELECT COUNT(*) AS n FROM stay_charge_runs WHERE status = 'draft'"
        ),
        "posted_charge_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(total_cents), 0) AS total FROM stay_charge_runs"
            " WHERE status = 'posted'",
            (),
        ),
        "active_peak_plans": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_peak_plans WHERE status = 'active'"
            " AND starts_on <= ? AND ? <= ends_on",
            (text, text),
        ),
        "ready": overdue == 0 and reported_claims == 0,
    }
