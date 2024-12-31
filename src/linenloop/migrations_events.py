"""Schema migration v50: events and leisure venues.

Public events and leisure venues are not banqueting: a festival
site, stadium, gym or spa books linen against a public schedule,
pays a damage deposit that is held, partly forfeited against graded
loss and damage, and released to the cent, and takes delivery and
collection in windows that must not collide with the event itself,
with other events at the venue, or with the venue's loading bays.
Gyms and spas additionally carry a standing towel depth driven by
membership, visit rate and a peak profile.

This round is distinct from the hospitality banqueting tables
(``event_orders`` and friends): every table here is ``events_*``
and every module is ``events_*``. All money is integer USD cents.
Deposit movements are the ledger; the booking's held / released /
forfeited columns are its exact mirror, checked by doctor.
"""

from __future__ import annotations

EVENTS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        50,
        """
        CREATE TABLE events_venues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            capacity INTEGER NOT NULL,
            loading_bays INTEGER NOT NULL DEFAULT 1,
            late_fee_cents_per_hour INTEGER NOT NULL DEFAULT 0,
            address TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE events_venue_holds (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES events_venues(id),
            kind TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_events_holds_venue
            ON events_venue_holds(venue_id, starts_at, ends_at);
        CREATE TABLE events_packages (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_kinds TEXT NOT NULL,
            min_attendance INTEGER NOT NULL DEFAULT 1,
            deposit_buffer_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE events_package_lines (
            id INTEGER PRIMARY KEY,
            package_id INTEGER NOT NULL REFERENCES events_packages(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            qty_per_100 INTEGER NOT NULL,
            unit_rental_cents INTEGER NOT NULL,
            unit_deposit_cents INTEGER NOT NULL,
            UNIQUE (package_id, item_id)
        );
        CREATE TABLE events_bookings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES events_venues(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            package_id INTEGER NOT NULL REFERENCES events_packages(id),
            title TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            expected_attendance INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            rental_total_cents INTEGER NOT NULL DEFAULT 0,
            deposit_required_cents INTEGER NOT NULL DEFAULT 0,
            deposit_held_cents INTEGER NOT NULL DEFAULT 0,
            deposit_released_cents INTEGER NOT NULL DEFAULT 0,
            deposit_forfeited_cents INTEGER NOT NULL DEFAULT 0,
            damage_charges_cents INTEGER NOT NULL DEFAULT 0,
            loss_charges_cents INTEGER NOT NULL DEFAULT 0,
            late_fees_cents INTEGER NOT NULL DEFAULT 0,
            collection_counted INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            cancelled_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_events_bookings_venue
            ON events_bookings(venue_id, starts_at, ends_at, status);
        CREATE TABLE events_booking_lines (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL REFERENCES events_bookings(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            planned_qty INTEGER NOT NULL,
            delivered_qty INTEGER NOT NULL DEFAULT 0,
            returned_good_qty INTEGER NOT NULL DEFAULT 0,
            damaged_minor_qty INTEGER NOT NULL DEFAULT 0,
            damaged_major_qty INTEGER NOT NULL DEFAULT 0,
            lost_qty INTEGER NOT NULL DEFAULT 0,
            unit_rental_cents INTEGER NOT NULL,
            unit_deposit_cents INTEGER NOT NULL,
            unit_replacement_cents INTEGER NOT NULL,
            rental_cents INTEGER NOT NULL,
            deposit_cents INTEGER NOT NULL,
            charges_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (booking_id, item_id)
        );
        CREATE TABLE events_deposit_movements (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL REFERENCES events_bookings(id),
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            on_date TEXT NOT NULL,
            reference TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_events_deposits_booking
            ON events_deposit_movements(booking_id, kind);
        CREATE TABLE events_windows (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            booking_id INTEGER NOT NULL REFERENCES events_bookings(id),
            kind TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            actual_at TEXT NOT NULL DEFAULT '',
            late_minutes INTEGER NOT NULL DEFAULT 0,
            late_fee_cents INTEGER NOT NULL DEFAULT 0,
            crew TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_events_windows_booking
            ON events_windows(booking_id, kind, status);
        CREATE TABLE events_counts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            booking_id INTEGER NOT NULL REFERENCES events_bookings(id),
            phase TEXT NOT NULL,
            counted_at TEXT NOT NULL,
            counted_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (booking_id, phase)
        );
        CREATE TABLE events_count_lines (
            id INTEGER PRIMARY KEY,
            count_id INTEGER NOT NULL REFERENCES events_counts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            counted_qty INTEGER NOT NULL,
            damaged_minor_qty INTEGER NOT NULL DEFAULT 0,
            damaged_major_qty INTEGER NOT NULL DEFAULT 0,
            UNIQUE (count_id, item_id)
        );
        CREATE TABLE events_towel_profiles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES events_venues(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            members INTEGER NOT NULL,
            visits_per_member_week_milli INTEGER NOT NULL,
            towels_per_visit_milli INTEGER NOT NULL,
            peak_bps INTEGER NOT NULL,
            peak_days TEXT NOT NULL,
            turnaround_days INTEGER NOT NULL,
            safety_bps INTEGER NOT NULL DEFAULT 0,
            par_stock INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (venue_id, item_id)
        );
        CREATE TABLE events_membership_snapshots (
            id INTEGER PRIMARY KEY,
            profile_id INTEGER NOT NULL REFERENCES events_towel_profiles(id),
            on_date TEXT NOT NULL,
            members INTEGER NOT NULL,
            visits INTEGER NOT NULL,
            towels_used INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (profile_id, on_date)
        );
        CREATE TABLE events_settlements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            booking_id INTEGER NOT NULL UNIQUE REFERENCES events_bookings(id),
            status TEXT NOT NULL DEFAULT 'draft',
            rental_cents INTEGER NOT NULL,
            damage_cents INTEGER NOT NULL,
            loss_cents INTEGER NOT NULL,
            late_fees_cents INTEGER NOT NULL,
            total_charges_cents INTEGER NOT NULL,
            deposit_held_cents INTEGER NOT NULL,
            deposit_forfeited_cents INTEGER NOT NULL,
            deposit_released_cents INTEGER NOT NULL,
            balance_due_cents INTEGER NOT NULL,
            generated_by TEXT NOT NULL,
            generated_on TEXT NOT NULL,
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE events_settlement_lines (
            id INTEGER PRIMARY KEY,
            settlement_id INTEGER NOT NULL REFERENCES events_settlements(id),
            kind TEXT NOT NULL,
            description TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
        );
        CREATE INDEX idx_events_settlement_lines
            ON events_settlement_lines(settlement_id, kind);
        """,
    ),
)
