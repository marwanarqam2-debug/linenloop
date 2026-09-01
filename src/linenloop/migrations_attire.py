"""Schema migration v76: retail II -- the attire hire counter.

Fashion rental, costume hire and workwear retail fitting. Garments
are individual pieces with size, condition grade, daily rental
value, replacement value, a deposit share and a cleaning buffer;
ensembles are costume sets whose pieces are child rows, so
completeness is a query, not an opinion. Members carry a tier
discount and a credits balance that reconciles granted minus spent.
Bookings reserve a garment or an ensemble for an inclusive range
and snapshot the whole price -- base, peak uplift, discount,
credits, net, deposit due -- so a later rate change never reprices
a hire already promised. The deposit ledger is child rows (held,
applied, refunded, forfeited) and its balance is always derived.
Damage assessments grade the charge and record the approver.
Wearers carry size profiles; fittings book a fitter's slot;
alterations track retail tailoring; cleaning jobs are the
turnaround queue between hires; seasons carry guarded peak uplift.

Money stays integer USD cents, ratios are basis points, and no
REAL column exists anywhere in the round. Customer, fitter, tailor
and employer references are coded strings validated in the domain.
"""

from __future__ import annotations

ATTIRE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        76,
        """
        CREATE TABLE attire_garments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            size_label TEXT NOT NULL,
            colour TEXT NOT NULL DEFAULT '',
            condition_grade TEXT NOT NULL DEFAULT 'excellent',
            status TEXT NOT NULL DEFAULT 'available',
            daily_rate_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            deposit_bps INTEGER NOT NULL DEFAULT 5000,
            cleaning_buffer_days INTEGER NOT NULL DEFAULT 1,
            acquired_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_garments_status
            ON attire_garments(status, category, size_label);
        CREATE TABLE attire_ensembles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            daily_rate_cents INTEGER NOT NULL,
            deposit_bps INTEGER NOT NULL DEFAULT 5000,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_ensembles_status
            ON attire_ensembles(status, category);
        CREATE TABLE attire_ensemble_pieces (
            id INTEGER PRIMARY KEY,
            ensemble_id INTEGER NOT NULL REFERENCES attire_ensembles(id),
            garment_id INTEGER NOT NULL REFERENCES attire_garments(id),
            role TEXT NOT NULL,
            required INTEGER NOT NULL DEFAULT 1,
            UNIQUE (ensemble_id, garment_id),
            UNIQUE (ensemble_id, role)
        );
        CREATE INDEX idx_attire_pieces_ensemble
            ON attire_ensemble_pieces(ensemble_id, required);
        CREATE INDEX idx_attire_pieces_garment
            ON attire_ensemble_pieces(garment_id);
        CREATE TABLE attire_members (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'standard',
            status TEXT NOT NULL DEFAULT 'active',
            discount_bps INTEGER NOT NULL DEFAULT 0,
            credits_balance_cents INTEGER NOT NULL DEFAULT 0,
            credits_granted_cents INTEGER NOT NULL DEFAULT 0,
            credits_spent_cents INTEGER NOT NULL DEFAULT 0,
            joined_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_members_status
            ON attire_members(status, tier, expires_on);
        CREATE TABLE attire_seasons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'all',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            uplift_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_seasons_window
            ON attire_seasons(status, category, starts_on, ends_on);
        CREATE TABLE attire_wearers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            employer TEXT NOT NULL DEFAULT '',
            chest_cm INTEGER NOT NULL DEFAULT 0,
            waist_cm INTEGER NOT NULL DEFAULT 0,
            inseam_cm INTEGER NOT NULL DEFAULT 0,
            shoe_size_x10 INTEGER NOT NULL DEFAULT 0,
            preferred_fit TEXT NOT NULL DEFAULT 'regular',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE attire_bookings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer TEXT NOT NULL,
            member_id INTEGER REFERENCES attire_members(id),
            garment_id INTEGER REFERENCES attire_garments(id),
            ensemble_id INTEGER REFERENCES attire_ensembles(id),
            season_id INTEGER REFERENCES attire_seasons(id),
            status TEXT NOT NULL DEFAULT 'reserved',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            hire_days INTEGER NOT NULL,
            daily_rate_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            buffer_days INTEGER NOT NULL DEFAULT 1,
            base_cents INTEGER NOT NULL,
            uplift_bps INTEGER NOT NULL DEFAULT 0,
            uplift_cents INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL,
            discount_bps INTEGER NOT NULL DEFAULT 0,
            discount_cents INTEGER NOT NULL DEFAULT 0,
            credits_used_cents INTEGER NOT NULL DEFAULT 0,
            net_cents INTEGER NOT NULL,
            deposit_cents INTEGER NOT NULL,
            dispatched_on TEXT NOT NULL DEFAULT '',
            returned_on TEXT NOT NULL DEFAULT '',
            late_days INTEGER NOT NULL DEFAULT 0,
            late_fee_cents INTEGER NOT NULL DEFAULT 0,
            charges_cents INTEGER NOT NULL DEFAULT 0,
            extra_due_cents INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_bookings_garment
            ON attire_bookings(garment_id, status, starts_on, ends_on);
        CREATE INDEX idx_attire_bookings_ensemble
            ON attire_bookings(ensemble_id, status, starts_on, ends_on);
        CREATE INDEX idx_attire_bookings_status
            ON attire_bookings(status, starts_on);
        CREATE TABLE attire_deposit_entries (
            id INTEGER PRIMARY KEY,
            booking_id INTEGER NOT NULL REFERENCES attire_bookings(id),
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            on_date TEXT NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (booking_id, kind)
        );
        CREATE INDEX idx_attire_deposits_booking
            ON attire_deposit_entries(booking_id, kind);
        CREATE TABLE attire_damage (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            booking_id INTEGER NOT NULL REFERENCES attire_bookings(id),
            garment_id INTEGER NOT NULL REFERENCES attire_garments(id),
            grade TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'assessed',
            charge_cents INTEGER NOT NULL,
            assessed_by TEXT NOT NULL,
            assessed_on TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_damage_booking
            ON attire_damage(booking_id, status);
        CREATE TABLE attire_fittings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            wearer_id INTEGER NOT NULL REFERENCES attire_wearers(id),
            fitter TEXT NOT NULL,
            kind TEXT NOT NULL,
            on_date TEXT NOT NULL,
            slot TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'booked',
            completed_on TEXT NOT NULL DEFAULT '',
            outcome TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_fittings_fitter
            ON attire_fittings(fitter, on_date, slot, status);
        CREATE INDEX idx_attire_fittings_wearer
            ON attire_fittings(wearer_id, on_date, status);
        CREATE TABLE attire_alterations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            wearer_id INTEGER NOT NULL REFERENCES attire_wearers(id),
            garment_id INTEGER REFERENCES attire_garments(id),
            kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            charge_cents INTEGER NOT NULL,
            tailor TEXT NOT NULL,
            requested_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            ready_on TEXT NOT NULL DEFAULT '',
            collected_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_alterations_status
            ON attire_alterations(status, due_on);
        CREATE TABLE attire_cleaning (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            garment_id INTEGER NOT NULL REFERENCES attire_garments(id),
            booking_id INTEGER REFERENCES attire_bookings(id),
            kind TEXT NOT NULL DEFAULT 'standard',
            status TEXT NOT NULL DEFAULT 'queued',
            queued_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            completed_on TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_attire_cleaning_status
            ON attire_cleaning(status, due_on);
        CREATE INDEX idx_attire_cleaning_garment
            ON attire_cleaning(garment_id, status);
        """,
    ),
)
