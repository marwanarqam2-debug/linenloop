"""Schema migration v67: leisure & sport linen programmes.

Stadiums, gyms and spas do not consume linen like hotels: demand
arrives as a fixture crowd, a membership base and a treatment
diary, and it leaves as matchday kits on a turnaround clock,
towels exchanged at a point and counted for loss, and robes and
sheets per spa session. This round models that shape: venues
with capacity and zones, a fixture calendar whose attendance
drives an exact towel demand, gym chains and sites with
membership tiers and memberships capped by site capacity, towel
programmes owned by a venue or a gym site with exchange points
and reconciled counts (issued, returned, damaged, lost), spa
treatments and sessions, matchday turnaround jobs with a late
penalty, charge runs that split a pool across venues and sites
by largest remainder, season passes redeemed against fixtures,
and peak demand plans whose required stock is exact.

Money is integer USD cents, ratios basis points, moments stored
to the minute; no float is ever stored. Member and holder
references are coded strings validated in the domain, so no
personal data is held and these records stand independent of the
operational data they summarise.
"""

from __future__ import annotations

LEISURE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        67,
        """
        CREATE TABLE leisure_venues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_kind TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            capacity INTEGER NOT NULL,
            hospitality_capacity INTEGER NOT NULL DEFAULT 0,
            changing_rooms INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_venues_kind ON leisure_venues(venue_kind, status);
        CREATE TABLE leisure_venue_zones (
            id INTEGER PRIMARY KEY,
            venue_id INTEGER NOT NULL REFERENCES leisure_venues(id),
            name TEXT NOT NULL,
            capacity INTEGER NOT NULL,
            towel_points INTEGER NOT NULL DEFAULT 0,
            UNIQUE (venue_id, name)
        );
        CREATE INDEX idx_leisure_zones_venue ON leisure_venue_zones(venue_id, name);
        CREATE TABLE leisure_fixtures (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES leisure_venues(id),
            name TEXT NOT NULL,
            fixture_kind TEXT NOT NULL DEFAULT 'match',
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            expected_attendance INTEGER NOT NULL DEFAULT 0,
            actual_attendance INTEGER NOT NULL DEFAULT 0,
            towels_per_attendee_bps INTEGER NOT NULL DEFAULT 0,
            demand_towels INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'scheduled',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_fixtures_venue
            ON leisure_fixtures(venue_id, starts_at, status);
        CREATE TABLE leisure_gym_chains (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            region TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE leisure_gym_sites (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            chain_id INTEGER NOT NULL REFERENCES leisure_gym_chains(id),
            name TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            member_capacity INTEGER NOT NULL,
            towel_points INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_sites_chain ON leisure_gym_sites(chain_id, status);
        CREATE TABLE leisure_membership_tiers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            chain_id INTEGER NOT NULL REFERENCES leisure_gym_chains(id),
            name TEXT NOT NULL,
            monthly_fee_cents INTEGER NOT NULL DEFAULT 0,
            towel_allowance INTEGER NOT NULL DEFAULT 0,
            guest_passes INTEGER NOT NULL DEFAULT 0,
            freeze_days INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (chain_id, name)
        );
        CREATE INDEX idx_leisure_tiers_chain ON leisure_membership_tiers(chain_id, status);
        CREATE TABLE leisure_memberships (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES leisure_gym_sites(id),
            tier_id INTEGER NOT NULL REFERENCES leisure_membership_tiers(id),
            member_ref TEXT NOT NULL,
            started_on TEXT NOT NULL,
            ends_on TEXT NOT NULL DEFAULT '',
            monthly_fee_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_memberships_site
            ON leisure_memberships(site_id, status, started_on);
        CREATE INDEX idx_leisure_memberships_member
            ON leisure_memberships(member_ref, status);
        CREATE TABLE leisure_towel_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            venue_id INTEGER REFERENCES leisure_venues(id),
            gym_site_id INTEGER REFERENCES leisure_gym_sites(id),
            item_kind TEXT NOT NULL DEFAULT 'bath_towel',
            par_level INTEGER NOT NULL,
            exchange_fee_cents INTEGER NOT NULL DEFAULT 0,
            loss_fee_cents INTEGER NOT NULL DEFAULT 0,
            max_loss_bps INTEGER NOT NULL DEFAULT 500,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_programmes_owner
            ON leisure_towel_programmes(venue_id, gym_site_id, status);
        CREATE TABLE leisure_exchange_points (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES leisure_towel_programmes(id),
            name TEXT NOT NULL,
            par_level INTEGER NOT NULL DEFAULT 0,
            UNIQUE (programme_id, name)
        );
        CREATE INDEX idx_leisure_points_programme
            ON leisure_exchange_points(programme_id, name);
        CREATE TABLE leisure_towel_counts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES leisure_towel_programmes(id),
            counted_on TEXT NOT NULL,
            issued_count INTEGER NOT NULL DEFAULT 0,
            returned_count INTEGER NOT NULL DEFAULT 0,
            damaged_count INTEGER NOT NULL DEFAULT 0,
            lost_count INTEGER NOT NULL DEFAULT 0,
            loss_bps INTEGER NOT NULL DEFAULT 0,
            exchange_charge_cents INTEGER NOT NULL DEFAULT 0,
            loss_charge_cents INTEGER NOT NULL DEFAULT 0,
            total_charge_cents INTEGER NOT NULL DEFAULT 0,
            exceeds_limit INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_counts_programme
            ON leisure_towel_counts(programme_id, counted_on, status);
        CREATE TABLE leisure_spa_treatments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES leisure_venues(id),
            name TEXT NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            price_cents INTEGER NOT NULL DEFAULT 0,
            linen_fee_cents INTEGER NOT NULL DEFAULT 0,
            towels_per_session INTEGER NOT NULL DEFAULT 0,
            robes_per_session INTEGER NOT NULL DEFAULT 0,
            sheets_per_session INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (venue_id, name)
        );
        CREATE INDEX idx_leisure_treatments_venue
            ON leisure_spa_treatments(venue_id, status);
        CREATE TABLE leisure_spa_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            treatment_id INTEGER NOT NULL REFERENCES leisure_spa_treatments(id),
            session_on TEXT NOT NULL,
            session_count INTEGER NOT NULL,
            towels_used INTEGER NOT NULL DEFAULT 0,
            robes_used INTEGER NOT NULL DEFAULT 0,
            sheets_used INTEGER NOT NULL DEFAULT 0,
            linen_charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_sessions_treatment
            ON leisure_spa_sessions(treatment_id, session_on);
        CREATE TABLE leisure_turnaround_jobs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES leisure_venues(id),
            fixture_id INTEGER REFERENCES leisure_fixtures(id),
            collected_at TEXT NOT NULL,
            due_at TEXT NOT NULL,
            returned_at TEXT NOT NULL DEFAULT '',
            pieces INTEGER NOT NULL DEFAULT 0,
            weight_grams INTEGER NOT NULL DEFAULT 0,
            value_cents INTEGER NOT NULL DEFAULT 0,
            penalty_bps_per_hour INTEGER NOT NULL DEFAULT 0,
            turnaround_minutes INTEGER NOT NULL DEFAULT 0,
            late_minutes INTEGER NOT NULL DEFAULT 0,
            penalty_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'collected',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_jobs_venue
            ON leisure_turnaround_jobs(venue_id, status, due_at);
        CREATE TABLE leisure_charge_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            driver_kind TEXT NOT NULL,
            pool_cents INTEGER NOT NULL,
            driver_total INTEGER NOT NULL DEFAULT 0,
            allocated_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_charge_runs_period
            ON leisure_charge_runs(period_end, status);
        CREATE TABLE leisure_charge_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES leisure_charge_runs(id),
            subject_kind TEXT NOT NULL,
            subject_code TEXT NOT NULL,
            driver_qty INTEGER NOT NULL DEFAULT 0,
            share_bps INTEGER NOT NULL DEFAULT 0,
            allocated_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, subject_kind, subject_code)
        );
        CREATE INDEX idx_leisure_charge_lines_run ON leisure_charge_lines(run_id, subject_code);
        CREATE TABLE leisure_season_passes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES leisure_venues(id),
            holder_ref TEXT NOT NULL,
            season_label TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            price_cents INTEGER NOT NULL DEFAULT 0,
            included_fixtures INTEGER NOT NULL,
            used_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_passes_venue
            ON leisure_season_passes(venue_id, status, ends_on);
        CREATE TABLE leisure_pass_admissions (
            id INTEGER PRIMARY KEY,
            pass_id INTEGER NOT NULL REFERENCES leisure_season_passes(id),
            fixture_id INTEGER NOT NULL REFERENCES leisure_fixtures(id),
            admitted_on TEXT NOT NULL,
            UNIQUE (pass_id, fixture_id)
        );
        CREATE INDEX idx_leisure_admissions_pass ON leisure_pass_admissions(pass_id, admitted_on);
        CREATE TABLE leisure_peak_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            venue_id INTEGER NOT NULL REFERENCES leisure_venues(id),
            name TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            baseline_daily_towels INTEGER NOT NULL,
            peak_multiplier_bps INTEGER NOT NULL DEFAULT 10000,
            buffer_bps INTEGER NOT NULL DEFAULT 0,
            required_stock INTEGER NOT NULL DEFAULT 0,
            planned_stock INTEGER NOT NULL DEFAULT 0,
            shortfall INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_leisure_peak_venue ON leisure_peak_plans(venue_id, status, period_end);
        CREATE TABLE leisure_peak_days (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES leisure_peak_plans(id),
            plan_on TEXT NOT NULL,
            expected_visitors INTEGER NOT NULL DEFAULT 0,
            towels_per_visitor_bps INTEGER NOT NULL DEFAULT 0,
            expected_towels INTEGER NOT NULL DEFAULT 0,
            UNIQUE (plan_id, plan_on)
        );
        CREATE INDEX idx_leisure_peak_days_plan ON leisure_peak_days(plan_id, plan_on);
        """,
    ),
)
