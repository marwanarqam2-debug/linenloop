"""Schema migration v75: education II -- campus operations.

Care-education keeps personal garments for residents and pupils;
nothing ran the institution around them. This round adds that
operation. Institutions (university, boarding, day, sports academy)
carry the daily changeover crew capacity every wave is checked
against, and term calendars bound arrival and departure. Halls hold
bed capacity, occupancy and a bed-linen programme whose par level
is derived from occupancy plus a spare ratio, stored so the figure
a hall was stocked to stays provable after occupancy moves.
Changeover waves turn beds at term edges under crew capacity, with
the daily load stored beside the beds it was spread from. Teams
hold kit stock at a replacement unit cost and damage ratio;
fixtures issue kit against that stock and price loss and damage on
return, the charge settled or waived by a second person. Fitting
sessions book intake cohorts against a hard capacity. Student
laundry credit is a prepaid ledger: entries prove every balance,
which can never go negative. Lost property carries a claim
deadline after which disposal is lawful. Charge runs apportion a
total across halls or teams by largest remainder, approved by a
second person before posting, lines reconciling to the cent.

Money stays integer USD cents, ratios are basis points, and no
REAL column exists anywhere in the round. Student, cohort,
claimant and opponent references are coded strings validated in
the domain; the institution is the tenant every child hangs from.
"""

from __future__ import annotations

CAMPUS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        75,
        """
        CREATE TABLE campus_institutions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            crew_beds_per_day INTEGER NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_institutions_kind
            ON campus_institutions(kind, code);
        CREATE TABLE campus_terms (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            label TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            arrival_on TEXT NOT NULL,
            departure_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_terms_institution
            ON campus_terms(institution_id, starts_on);
        CREATE TABLE campus_halls (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            name TEXT NOT NULL,
            bed_capacity INTEGER NOT NULL,
            occupied_beds INTEGER NOT NULL DEFAULT 0,
            spare_bps INTEGER NOT NULL DEFAULT 0,
            changes_per_week INTEGER NOT NULL DEFAULT 1,
            par_sets INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_halls_institution
            ON campus_halls(institution_id, status, code);
        CREATE TABLE campus_teams (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            name TEXT NOT NULL,
            sport TEXT NOT NULL,
            squad_size INTEGER NOT NULL,
            kit_sets INTEGER NOT NULL DEFAULT 0,
            unit_cost_cents INTEGER NOT NULL,
            damage_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_teams_institution
            ON campus_teams(institution_id, status, sport);
        CREATE TABLE campus_fittings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            cohort TEXT NOT NULL,
            session_on TEXT NOT NULL,
            capacity INTEGER NOT NULL,
            booked INTEGER NOT NULL DEFAULT 0,
            attended INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'scheduled',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_fittings_institution
            ON campus_fittings(institution_id, status, session_on);
        CREATE TABLE campus_credit_accounts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            student_code TEXT NOT NULL,
            balance_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            opened_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (institution_id, student_code)
        );
        CREATE INDEX idx_campus_credit_institution
            ON campus_credit_accounts(institution_id, status, student_code);
        CREATE TABLE campus_lost_property (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            hall_id INTEGER REFERENCES campus_halls(id),
            kind TEXT NOT NULL,
            description TEXT NOT NULL,
            found_on TEXT NOT NULL,
            claim_deadline_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'held',
            claimed_by TEXT NOT NULL DEFAULT '',
            claimed_on TEXT NOT NULL DEFAULT '',
            disposed_on TEXT NOT NULL DEFAULT '',
            disposal_outcome TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_lost_institution
            ON campus_lost_property(institution_id, status, claim_deadline_on);
        CREATE TABLE campus_waves (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            term_id INTEGER NOT NULL REFERENCES campus_terms(id),
            hall_id INTEGER NOT NULL REFERENCES campus_halls(id),
            kind TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            beds INTEGER NOT NULL,
            daily_load_beds INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            confirmed_by TEXT NOT NULL DEFAULT '',
            confirmed_on TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_waves_term
            ON campus_waves(term_id, status, starts_on);
        CREATE INDEX idx_campus_waves_hall
            ON campus_waves(hall_id, status, starts_on);
        CREATE TABLE campus_fixtures (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            team_id INTEGER NOT NULL REFERENCES campus_teams(id),
            opponent_code TEXT NOT NULL,
            fixture_on TEXT NOT NULL,
            kits_needed INTEGER NOT NULL,
            kits_issued INTEGER NOT NULL DEFAULT 0,
            kits_returned INTEGER NOT NULL DEFAULT 0,
            kits_lost INTEGER NOT NULL DEFAULT 0,
            kits_damaged INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            charge_status TEXT NOT NULL DEFAULT 'none',
            status TEXT NOT NULL DEFAULT 'scheduled',
            issued_on TEXT NOT NULL DEFAULT '',
            returned_on TEXT NOT NULL DEFAULT '',
            returned_by TEXT NOT NULL DEFAULT '',
            settled_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_fixtures_team
            ON campus_fixtures(team_id, status, fixture_on);
        CREATE TABLE campus_credit_entries (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL
                REFERENCES campus_credit_accounts(id),
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            balance_after_cents INTEGER NOT NULL,
            entry_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_entries_account
            ON campus_credit_entries(account_id, entry_on, id);
        CREATE TABLE campus_charge_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL
                REFERENCES campus_institutions(id),
            term_id INTEGER REFERENCES campus_terms(id),
            label TEXT NOT NULL,
            basis TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            prepared_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            posted_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_campus_charge_runs_institution
            ON campus_charge_runs(institution_id, status, period_start);
        CREATE TABLE campus_charge_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES campus_charge_runs(id),
            target_kind TEXT NOT NULL,
            hall_id INTEGER REFERENCES campus_halls(id),
            team_id INTEGER REFERENCES campus_teams(id),
            target_code TEXT NOT NULL,
            weight INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            UNIQUE (run_id, target_kind, target_code)
        );
        CREATE INDEX idx_campus_charge_lines_run
            ON campus_charge_lines(run_id, target_code);
        """,
    ),
)
