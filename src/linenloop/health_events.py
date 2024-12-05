"""Doctor checks for events and leisure.

Failures are broken invariants the domain enforces on write --
deposit ledgers that do not mirror the booking, settlements whose
lines do not sum to their charges, booking lines whose returned,
damaged and lost quantities do not account for what was delivered,
confirmed bookings overlapping at one venue, windows inside the
event they serve. Warnings are states an operator should clear:
deposits still held on settled or cancelled bookings, missed
windows, towel profiles below required depth is reported by the
depth leaf, and bookings collected but not yet settled.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "events_bookings",
        "events_deposit_ledger_mirror",
        "SELECT COUNT(*) AS n FROM events_bookings b WHERE "
        "b.deposit_held_cents <> COALESCE((SELECT SUM(CASE kind WHEN 'hold' "
        "THEN amount_cents WHEN 'release' THEN -amount_cents "
        "WHEN 'forfeit' THEN -amount_cents ELSE 0 END) "
        "FROM events_deposit_movements m WHERE m.booking_id = b.id), 0) "
        "OR b.deposit_released_cents <> COALESCE((SELECT SUM(amount_cents) "
        "FROM events_deposit_movements m WHERE m.booking_id = b.id "
        "AND m.kind = 'release'), 0) "
        "OR b.deposit_forfeited_cents <> COALESCE((SELECT SUM(amount_cents) "
        "FROM events_deposit_movements m WHERE m.booking_id = b.id "
        "AND m.kind = 'forfeit'), 0) OR b.deposit_held_cents < 0",
        "deposit held/released/forfeited mirror the movement ledger exactly",
        "{n} event booking(s) whose deposit columns do not mirror the ledger",
    ),
    fail(
        "events_bookings",
        "events_booking_line_totals",
        "SELECT COUNT(*) AS n FROM events_bookings b WHERE "
        "b.rental_total_cents <> COALESCE((SELECT SUM(rental_cents) "
        "FROM events_booking_lines l WHERE l.booking_id = b.id), 0) "
        "OR b.damage_charges_cents + b.loss_charges_cents <> "
        "COALESCE((SELECT SUM(charges_cents) FROM events_booking_lines l "
        "WHERE l.booking_id = b.id), 0)",
        "booking rental and charge totals match their lines",
        "{n} event booking(s) whose totals do not match their lines",
    ),
    fail(
        "events_booking_lines",
        "events_line_quantity_accounting",
        "SELECT COUNT(*) AS n FROM events_booking_lines l "
        "JOIN events_bookings b ON b.id = l.booking_id "
        "WHERE b.collection_counted = 1 AND l.delivered_qty <> "
        "l.returned_good_qty + l.damaged_minor_qty + l.damaged_major_qty + l.lost_qty",
        "collected lines account for every delivered piece",
        "{n} booking line(s) whose quantities do not account for delivery",
    ),
    fail(
        "events_bookings",
        "events_venue_double_booking",
        "SELECT COUNT(*) AS n FROM events_bookings a JOIN events_bookings b "
        "ON b.venue_id = a.venue_id AND b.id > a.id "
        "WHERE a.status IN ('confirmed','delivered','in_progress','collected') "
        "AND b.status IN ('confirmed','delivered','in_progress','collected') "
        "AND a.starts_at < b.ends_at AND b.starts_at < a.ends_at",
        "no venue carries two overlapping live event bookings",
        "{n} overlapping live booking pair(s) at one venue",
    ),
    fail(
        "events_windows",
        "events_window_schedule",
        "SELECT COUNT(*) AS n FROM events_windows w "
        "JOIN events_bookings b ON b.id = w.booking_id "
        "WHERE w.status <> 'cancelled' AND ("
        "(w.kind = 'delivery' AND w.window_end > b.starts_at) OR "
        "(w.kind = 'collection' AND w.window_start < b.ends_at) OR "
        "w.window_end <= w.window_start)",
        "delivery windows end before the event, collection starts after it",
        "{n} event window(s) colliding with the event schedule",
    ),
    fail(
        "events_settlements",
        "events_settlement_reconciliation",
        "SELECT COUNT(*) AS n FROM events_settlements s WHERE "
        "s.total_charges_cents <> s.rental_cents + s.damage_cents "
        "+ s.loss_cents + s.late_fees_cents "
        "OR s.total_charges_cents <> COALESCE((SELECT SUM(amount_cents) "
        "FROM events_settlement_lines l WHERE l.settlement_id = s.id "
        "AND l.kind IN ('rental','damage','loss','late_fee')), 0) "
        "OR s.balance_due_cents <> s.total_charges_cents - s.deposit_forfeited_cents",
        "settlements reconcile charges, lines and balance exactly",
        "{n} settlement(s) that do not reconcile",
    ),
    fail(
        "events_settlements",
        "events_settlement_segregation",
        "SELECT COUNT(*) AS n FROM events_settlements "
        "WHERE status = 'finalised' AND finalised_by = generated_by",
        "settlement finalisation is segregated from generation",
        "{n} settlement(s) finalised by their own generator",
    ),
    fail(
        "events_venues",
        "events_venue_capacity",
        "SELECT COUNT(*) AS n FROM events_bookings b "
        "JOIN events_venues v ON v.id = b.venue_id "
        "WHERE b.status <> 'cancelled' AND b.expected_attendance > v.capacity",
        "expected attendance never exceeds venue capacity",
        "{n} booking(s) expecting more people than the venue holds",
    ),
    fail(
        "events_towel_profiles",
        "events_towel_profile_venues",
        "SELECT COUNT(*) AS n FROM events_towel_profiles p "
        "JOIN events_venues v ON v.id = p.venue_id "
        "WHERE v.kind NOT IN ('gym','spa','leisure_centre')",
        "towel depth profiles sit only on gym/spa/leisure venues",
        "{n} towel profile(s) on a venue with no membership towel demand",
    ),
    warn(
        "events_bookings",
        "events_deposit_held_after_close",
        "SELECT COUNT(*) AS n FROM events_bookings "
        "WHERE status IN ('settled','cancelled') AND deposit_held_cents > 0",
        "no deposit still held on a settled or cancelled booking",
        "{n} closed booking(s) still holding a deposit",
    ),
    warn(
        "events_windows",
        "events_windows_missed",
        "SELECT COUNT(*) AS n FROM events_windows WHERE status = 'missed'",
        "no missed delivery or collection windows",
        "{n} missed event window(s)",
    ),
    warn(
        "events_bookings",
        "events_collected_unsettled",
        "SELECT COUNT(*) AS n FROM events_bookings b WHERE b.status = 'collected' "
        "AND NOT EXISTS (SELECT 1 FROM events_settlements s "
        "WHERE s.booking_id = b.id AND s.status = 'finalised')",
        "every collected booking is settled",
        "{n} collected booking(s) awaiting settlement",
    ),
    warn(
        "events_bookings",
        "events_confirmed_underheld",
        "SELECT COUNT(*) AS n FROM events_bookings "
        "WHERE status IN ('confirmed','delivered','in_progress') "
        "AND deposit_held_cents + deposit_forfeited_cents < deposit_required_cents",
        "live bookings hold their full required deposit",
        "{n} live booking(s) holding less than the required deposit",
    ),
)


def events_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
