"""Events and leisure tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: venues
and their holds, packages and lines, bookings and their lines,
deposit movements, windows, counts and count lines, towel
profiles and membership snapshots, settlements and their lines.
Deposit movements travel with the snapshot, so a restored database
still reconciles held, released and forfeited to the cent.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "events_venues": column_tuple(
        "id code name kind capacity loading_bays late_fee_cents_per_hour "
        "address status created_by created_at"
    ),
    "events_venue_holds": column_tuple(
        "id code venue_id kind starts_at ends_at reason status created_by created_at"
    ),
    "events_packages": column_tuple(
        "id code name venue_kinds min_attendance deposit_buffer_bps status created_by created_at"
    ),
    "events_package_lines": column_tuple(
        "id package_id item_id qty_per_100 unit_rental_cents unit_deposit_cents"
    ),
    "events_bookings": column_tuple(
        "id code venue_id customer_id package_id title starts_at ends_at "
        "expected_attendance status rental_total_cents deposit_required_cents "
        "deposit_held_cents deposit_released_cents deposit_forfeited_cents "
        "damage_charges_cents loss_charges_cents late_fees_cents "
        "collection_counted created_by created_at cancelled_reason"
    ),
    "events_booking_lines": column_tuple(
        "id booking_id item_id planned_qty delivered_qty returned_good_qty "
        "damaged_minor_qty damaged_major_qty lost_qty unit_rental_cents "
        "unit_deposit_cents unit_replacement_cents rental_cents deposit_cents "
        "charges_cents"
    ),
    "events_deposit_movements": column_tuple(
        "id booking_id kind amount_cents on_date reference reason actor created_at"
    ),
    "events_windows": column_tuple(
        "id code booking_id kind window_start window_end status actual_at "
        "late_minutes late_fee_cents crew created_by created_at"
    ),
    "events_counts": column_tuple(
        "id code booking_id phase counted_at counted_by notes created_at"
    ),
    "events_count_lines": column_tuple(
        "id count_id item_id counted_qty damaged_minor_qty damaged_major_qty"
    ),
    "events_towel_profiles": column_tuple(
        "id code venue_id item_id members visits_per_member_week_milli "
        "towels_per_visit_milli peak_bps peak_days turnaround_days safety_bps "
        "par_stock status created_by created_at"
    ),
    "events_membership_snapshots": column_tuple(
        "id profile_id on_date members visits towels_used actor created_at"
    ),
    "events_settlements": column_tuple(
        "id code booking_id status rental_cents damage_cents loss_cents "
        "late_fees_cents total_charges_cents deposit_held_cents "
        "deposit_forfeited_cents deposit_released_cents balance_due_cents "
        "generated_by generated_on finalised_by finalised_on created_at"
    ),
    "events_settlement_lines": column_tuple("id settlement_id kind description amount_cents"),
}
