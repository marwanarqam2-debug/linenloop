"""Schema migration v71: hospitality II -- stay properties.

Hospitality I served hotels: room types, occupancy forecasts,
banqueting and towel programmes against a customer site. It never
modelled the places guests and residents actually sleep in when
the stay is not a hotel night -- serviced apartment blocks,
holiday parks that open for a season, and student halls let by
the term. This round adds that layer. A stay property (owned by
a customer) holds units whose kind must fit the property kind;
linen packs price a set of pieces and state the exact par a
changeover needs; seasons bound a park's opening and carry the
peak uplift its changeovers are quoted at; bookings occupy
apartment and park units with overlap refused, while student
rooms are let on whole-week term contracts instead. Changeovers
swap the linen between occupants under crew and unit conflict
checks, damage claims charge loss back through a second-person
decision, charge runs gather a period's changeover, claim, term
and shared-pool money into lines that sum exactly, and peak
plans state the sets a full house needs before it arrives.

Money is integer USD cents, ratios are basis points, and no REAL
column exists anywhere in the round. Customers and catalogue
items are real foreign keys; guests and residents are coded
references validated in the domain, because the laundry needs to
name who occupied a unit, not to hold their personal record.
"""

from __future__ import annotations

STAY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        71,
        """
        CREATE TABLE stay_properties (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            checkin_time TEXT NOT NULL DEFAULT '15:00',
            checkout_time TEXT NOT NULL DEFAULT '10:00',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_properties_customer
            ON stay_properties(customer_id, status, kind);
        CREATE TABLE stay_units (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            property_id INTEGER NOT NULL REFERENCES stay_properties(id),
            name TEXT NOT NULL,
            unit_kind TEXT NOT NULL,
            sleeps INTEGER NOT NULL,
            bedrooms INTEGER NOT NULL DEFAULT 0,
            bathrooms INTEGER NOT NULL DEFAULT 1,
            floor_label TEXT NOT NULL DEFAULT '',
            accessible INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_units_property
            ON stay_units(property_id, status, unit_kind);
        CREATE TABLE stay_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            unit_kind TEXT NOT NULL DEFAULT 'any',
            par_sets INTEGER NOT NULL DEFAULT 1,
            price_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_packs_status ON stay_packs(status, unit_kind);
        CREATE TABLE stay_pack_lines (
            id INTEGER PRIMARY KEY,
            pack_id INTEGER NOT NULL REFERENCES stay_packs(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            qty_per_set INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            UNIQUE (pack_id, item_id)
        );
        CREATE INDEX idx_stay_pack_lines_pack ON stay_pack_lines(pack_id, item_id);
        CREATE TABLE stay_seasons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            property_id INTEGER NOT NULL REFERENCES stay_properties(id),
            name TEXT NOT NULL,
            opens_on TEXT NOT NULL,
            closes_on TEXT NOT NULL,
            peak_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_seasons_property
            ON stay_seasons(property_id, status, opens_on, closes_on);
        CREATE TABLE stay_bookings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL REFERENCES stay_units(id),
            guest_ref TEXT NOT NULL,
            party_size INTEGER NOT NULL,
            arrives_on TEXT NOT NULL,
            departs_on TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'direct',
            status TEXT NOT NULL DEFAULT 'reserved',
            checked_in_on TEXT NOT NULL DEFAULT '',
            checked_out_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_bookings_unit
            ON stay_bookings(unit_id, status, arrives_on, departs_on);
        CREATE TABLE stay_changeovers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL REFERENCES stay_units(id),
            booking_id INTEGER REFERENCES stay_bookings(id),
            pack_id INTEGER NOT NULL REFERENCES stay_packs(id),
            kind TEXT NOT NULL DEFAULT 'turnover',
            scheduled_on TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            crew_code TEXT NOT NULL,
            sets_required INTEGER NOT NULL,
            quoted_charge_cents INTEGER NOT NULL,
            peak_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'scheduled',
            actual_sets INTEGER NOT NULL DEFAULT 0,
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_changeovers_unit
            ON stay_changeovers(unit_id, status, scheduled_on);
        CREATE INDEX idx_stay_changeovers_crew
            ON stay_changeovers(crew_code, status, scheduled_on);
        CREATE TABLE stay_term_contracts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL REFERENCES stay_units(id),
            resident_ref TEXT NOT NULL,
            guarantor_ref TEXT NOT NULL DEFAULT '',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            weeks INTEGER NOT NULL,
            weekly_charge_cents INTEGER NOT NULL,
            total_charge_cents INTEGER NOT NULL,
            deposit_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            move_in_on TEXT NOT NULL DEFAULT '',
            move_out_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_terms_unit
            ON stay_term_contracts(unit_id, status, starts_on, ends_on);
        CREATE TABLE stay_damage_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL REFERENCES stay_units(id),
            booking_id INTEGER REFERENCES stay_bookings(id),
            term_contract_id INTEGER REFERENCES stay_term_contracts(id),
            item_id INTEGER REFERENCES items(id),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_charge_cents INTEGER NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'reported',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            settled_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_claims_unit ON stay_damage_claims(unit_id, status);
        CREATE TABLE stay_charge_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            property_id INTEGER NOT NULL REFERENCES stay_properties(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            shared_pool_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            line_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            posted_by TEXT NOT NULL DEFAULT '',
            posted_on TEXT NOT NULL DEFAULT '',
            void_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_charge_runs_property
            ON stay_charge_runs(property_id, status, period_start, period_end);
        CREATE TABLE stay_charge_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES stay_charge_runs(id),
            unit_id INTEGER NOT NULL REFERENCES stay_units(id),
            source_kind TEXT NOT NULL,
            source_code TEXT NOT NULL,
            description TEXT NOT NULL,
            amount_cents INTEGER NOT NULL
        );
        CREATE INDEX idx_stay_charge_lines_run ON stay_charge_lines(run_id, unit_id);
        CREATE TABLE stay_peak_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            property_id INTEGER NOT NULL REFERENCES stay_properties(id),
            name TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            expected_occupancy_bps INTEGER NOT NULL,
            sets_per_unit INTEGER NOT NULL DEFAULT 1,
            extra_sets_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stay_peak_property
            ON stay_peak_plans(property_id, status, starts_on, ends_on);
        """,
    ),
)
