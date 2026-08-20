"""Doctor checks for the attire round.

Failures are broken invariants the domain enforces on write --
garments with impossible terms, active ensembles short of required
pieces, members whose credits do not reconcile granted minus
spent, overlapping active seasons in one category, bookings whose
price snapshot does not add up or that promise both a garment and
an ensemble (or neither), deposit ledgers that overdraw or settle
short, damage approved by its assessor above the threshold,
double-booked fitter slots, alterations collected before ready,
and cleaning completed before it was queued. Warnings are states
an operator should clear: draft ensembles, poor-condition pieces
still on the books, reserved bookings awaiting a deposit,
undecided damage, and cleaning still in the queue.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "attire_garments",
        "attire_garment_terms",
        "SELECT COUNT(*) AS n FROM attire_garments"
        " WHERE daily_rate_cents <= 0 OR replacement_cents <= 0"
        " OR daily_rate_cents > replacement_cents"
        " OR deposit_bps < 0 OR deposit_bps > 10000"
        " OR cleaning_buffer_days < 0 OR cleaning_buffer_days > 7"
        " OR category NOT IN ('dress', 'suit', 'costume', 'workwear',"
        "  'formal', 'accessory')"
        " OR condition_grade NOT IN ('pristine', 'excellent', 'good',"
        "  'fair', 'poor')"
        " OR status NOT IN ('available', 'hired', 'cleaning', 'repair', 'retired')",
        "garments carry possible terms, grades and statuses",
        "{n} garment(s) with impossible terms",
    ),
    fail(
        "attire_ensembles",
        "attire_ensemble_terms",
        "SELECT COUNT(*) AS n FROM attire_ensembles e"
        " WHERE e.daily_rate_cents <= 0 OR e.deposit_bps < 0"
        " OR e.deposit_bps > 10000"
        " OR (e.status = 'active' AND (SELECT COUNT(*) FROM attire_ensemble_pieces p"
        "      WHERE p.ensemble_id = e.id AND p.required = 1) < 2)",
        "active ensembles carry at least two required pieces",
        "{n} ensemble(s) with impossible terms or too few pieces",
    ),
    fail(
        "attire_ensemble_pieces",
        "attire_piece_terms",
        "SELECT COUNT(*) AS n FROM attire_ensemble_pieces"
        " WHERE required NOT IN (0, 1) OR role = ''",
        "ensemble pieces carry a role and a required flag",
        "{n} ensemble piece(s) with impossible terms",
    ),
    fail(
        "attire_members",
        "attire_member_credits",
        "SELECT COUNT(*) AS n FROM attire_members"
        " WHERE discount_bps < 0 OR discount_bps > 10000"
        " OR credits_balance_cents < 0 OR credits_granted_cents < 0"
        " OR credits_spent_cents < 0"
        " OR credits_balance_cents"
        "    <> credits_granted_cents - credits_spent_cents"
        " OR joined_on >= expires_on"
        " OR tier NOT IN ('standard', 'silver', 'gold', 'platinum')",
        "member credits reconcile granted minus spent",
        "{n} member(s) whose credits do not reconcile",
    ),
    fail(
        "attire_seasons",
        "attire_season_terms",
        "SELECT COUNT(*) AS n FROM attire_seasons s"
        " WHERE s.uplift_bps < 1 OR s.uplift_bps > 5000"
        " OR s.starts_on > s.ends_on"
        " OR (s.status = 'active' AND EXISTS"
        "     (SELECT 1 FROM attire_seasons o WHERE o.id <> s.id"
        "      AND o.status = 'active' AND o.category = s.category"
        "      AND o.starts_on <= s.ends_on AND o.ends_on >= s.starts_on))",
        "peak seasons are guarded and never overlap in a category",
        "{n} season(s) with impossible terms or an overlap",
    ),
    fail(
        "attire_wearers",
        "attire_wearer_profile",
        "SELECT COUNT(*) AS n FROM attire_wearers"
        " WHERE chest_cm < 0 OR chest_cm > 300 OR waist_cm < 0"
        " OR waist_cm > 300 OR inseam_cm < 0 OR inseam_cm > 200"
        " OR shoe_size_x10 < 0 OR shoe_size_x10 > 600"
        " OR preferred_fit NOT IN ('slim', 'regular', 'relaxed')",
        "wearer size profiles carry possible measurements",
        "{n} wearer(s) with impossible measurements",
    ),
    fail(
        "attire_bookings",
        "attire_booking_price",
        "SELECT COUNT(*) AS n FROM attire_bookings"
        " WHERE (garment_id IS NULL) = (ensemble_id IS NULL)"
        " OR starts_on > ends_on OR hire_days < 1 OR hire_days > 90"
        " OR base_cents <> daily_rate_cents * hire_days"
        " OR gross_cents <> base_cents + uplift_cents"
        " OR net_cents <> gross_cents - discount_cents - credits_used_cents"
        " OR net_cents < 0 OR deposit_cents < 0 OR late_fee_cents < 0"
        " OR late_fee_cents > replacement_cents"
        " OR uplift_bps < 0 OR uplift_bps > 5000"
        " OR discount_bps < 0 OR discount_bps > 10000"
        " OR (season_id IS NULL AND uplift_bps <> 0)"
        " OR (status IN ('dispatched', 'returned', 'settled')"
        "     AND dispatched_on = '')"
        " OR (status IN ('returned', 'settled') AND returned_on = '')"
        " OR (status = 'settled' AND charges_cents < late_fee_cents)",
        "booking price snapshots reconcile to the cent",
        "{n} booking(s) whose price or stamps do not reconcile",
    ),
    fail(
        "attire_deposit_entries",
        "attire_deposit_ledger",
        "SELECT COUNT(*) AS n FROM attire_bookings b"
        " WHERE (SELECT COALESCE(SUM(CASE WHEN kind = 'held'"
        "         THEN amount_cents ELSE -amount_cents END), 0)"
        "        FROM attire_deposit_entries d WHERE d.booking_id = b.id) < 0"
        " OR EXISTS (SELECT 1 FROM attire_deposit_entries d"
        "     WHERE d.booking_id = b.id AND (d.amount_cents <= 0"
        "     OR d.kind NOT IN ('held', 'applied', 'refunded', 'forfeited')))"
        " OR (b.status IN ('confirmed', 'dispatched', 'returned', 'settled',"
        "       'no_show')"
        "     AND (SELECT COALESCE(SUM(amount_cents), 0)"
        "          FROM attire_deposit_entries d"
        "          WHERE d.booking_id = b.id AND d.kind = 'held')"
        "         <> b.deposit_cents)"
        " OR (b.status IN ('settled', 'no_show', 'cancelled')"
        "     AND (SELECT COALESCE(SUM(CASE WHEN kind = 'held'"
        "           THEN amount_cents ELSE -amount_cents END), 0)"
        "          FROM attire_deposit_entries d WHERE d.booking_id = b.id)"
        "         <> 0)",
        "deposit ledgers never overdraw and close at zero",
        "{n} booking(s) whose deposit ledger does not reconcile",
    ),
    fail(
        "attire_damage",
        "attire_damage_approval",
        "SELECT COUNT(*) AS n FROM attire_damage"
        " WHERE charge_cents <= 0"
        " OR grade NOT IN ('minor', 'moderate', 'major', 'write_off')"
        " OR (status IN ('approved', 'rejected') AND (approved_by = ''"
        "     OR approved_on = '' OR approved_on < assessed_on))"
        " OR (status = 'approved' AND charge_cents > 25000"
        "     AND LOWER(approved_by) = LOWER(assessed_by))"
        " OR (status = 'assessed' AND approved_by <> '')",
        "damage charges are approved honestly, second-person when large",
        "{n} damage assessment(s) with impossible approval",
    ),
    fail(
        "attire_fittings",
        "attire_fitting_slots",
        "SELECT COUNT(*) AS n FROM attire_fittings f"
        " WHERE f.kind NOT IN ('workwear', 'costume', 'formal')"
        " OR f.slot NOT IN ('morning', 'midday', 'afternoon', 'evening')"
        " OR (f.status = 'completed' AND (f.completed_on = ''"
        "     OR f.completed_on < f.on_date OR f.outcome = ''))"
        " OR (f.status = 'booked' AND EXISTS"
        "     (SELECT 1 FROM attire_fittings o WHERE o.id <> f.id"
        "      AND o.status = 'booked' AND o.on_date = f.on_date"
        "      AND ((o.fitter = f.fitter AND o.slot = f.slot)"
        "           OR o.wearer_id = f.wearer_id)))",
        "fitter slots and wearer days are never double-booked",
        "{n} fitting(s) with impossible slots or completion",
    ),
    fail(
        "attire_alterations",
        "attire_alteration_terms",
        "SELECT COUNT(*) AS n FROM attire_alterations"
        " WHERE charge_cents <= 0 OR due_on < requested_on"
        " OR kind NOT IN ('hem', 'taper', 'waist', 'sleeve', 'repair', 'other')"
        " OR (status IN ('ready', 'collected') AND ready_on = '')"
        " OR (status = 'collected' AND (collected_on = ''"
        "     OR collected_on < ready_on))",
        "alterations carry possible charges and dated stamps",
        "{n} alteration(s) with impossible terms or stamps",
    ),
    fail(
        "attire_cleaning",
        "attire_cleaning_terms",
        "SELECT COUNT(*) AS n FROM attire_cleaning"
        " WHERE due_on < queued_on OR cost_cents < 0"
        " OR kind NOT IN ('standard', 'deep', 'costume')"
        " OR (status IN ('done', 'failed') AND (completed_on = ''"
        "     OR completed_on < queued_on))"
        " OR (status IN ('queued', 'in_progress') AND completed_on <> '')",
        "cleaning jobs carry possible windows and completion",
        "{n} cleaning job(s) with impossible terms",
    ),
    warn(
        "attire_ensembles",
        "attire_ensembles_draft",
        "SELECT COUNT(*) AS n FROM attire_ensembles WHERE status = 'draft'",
        "no ensembles left in draft",
        "{n} ensemble(s) left in draft",
    ),
    warn(
        "attire_garments",
        "attire_garments_poor",
        "SELECT COUNT(*) AS n FROM attire_garments"
        " WHERE condition_grade = 'poor' AND status <> 'retired'",
        "no poor-condition garments awaiting repair",
        "{n} poor-condition garment(s) awaiting repair",
    ),
    warn(
        "attire_bookings",
        "attire_bookings_reserved",
        "SELECT COUNT(*) AS n FROM attire_bookings WHERE status = 'reserved'",
        "no bookings awaiting a deposit",
        "{n} booking(s) awaiting a deposit",
    ),
    warn(
        "attire_damage",
        "attire_damage_undecided",
        "SELECT COUNT(*) AS n FROM attire_damage WHERE status = 'assessed'",
        "no damage assessments undecided",
        "{n} damage assessment(s) undecided",
    ),
    warn(
        "attire_cleaning",
        "attire_cleaning_queue",
        "SELECT COUNT(*) AS n FROM attire_cleaning WHERE status IN ('queued', 'in_progress')",
        "no cleaning jobs in the queue",
        "{n} cleaning job(s) in the queue",
    ),
)


def attire_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
