"""Schema migration v63: agriculture and food-production laundry.

Earlier rounds serve hotels, hospitals and factories in general;
none speaks the language of a farm or a food plant. This round
adds holdings and their sites, seasonal worker cohorts and the
garments issued to them, food-factory hygiene garment programmes
by zone with audit checks, harvest peak demand plans whose scarce
capacity is apportioned across weeks exactly, soil and
contamination grading charges split across grades to the cent,
and seasonal labour accommodation linen charged by occupied
bed-week.

Money is integer USD cents and ratios are basis points throughout.
Customer references are coded strings validated in the domain, not
foreign keys: a holding names its customer the way a delivery note
would, so these tables stay self-contained. Area is centi-hectares
so no float ever enters; dates are explicit, never clock-read.
"""

from __future__ import annotations

AGRI_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        63,
        """
        CREATE TABLE agri_holdings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            region TEXT NOT NULL,
            holding_kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_holdings_status
            ON agri_holdings(status, customer_code);
        CREATE TABLE agri_sites (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            holding_id INTEGER NOT NULL REFERENCES agri_holdings(id),
            name TEXT NOT NULL,
            site_kind TEXT NOT NULL,
            area_centihectares INTEGER NOT NULL DEFAULT 0,
            worker_capacity INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_sites_holding
            ON agri_sites(holding_id, status);
        CREATE TABLE agri_cohorts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES agri_sites(id),
            name TEXT NOT NULL,
            season TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            headcount INTEGER NOT NULL,
            sets_per_worker INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_cohorts_site
            ON agri_cohorts(site_id, status, starts_on);
        CREATE TABLE agri_garment_issues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            cohort_id INTEGER NOT NULL REFERENCES agri_cohorts(id),
            garment_kind TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            total_cents INTEGER NOT NULL,
            replacement_bps INTEGER NOT NULL DEFAULT 10000,
            issued_on TEXT NOT NULL,
            issued_by TEXT NOT NULL,
            returned_quantity INTEGER NOT NULL DEFAULT 0,
            lost_quantity INTEGER NOT NULL DEFAULT 0,
            lost_charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'issued',
            closed_on TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_issues_cohort
            ON agri_garment_issues(cohort_id, status, garment_kind);
        CREATE TABLE agri_hygiene_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES agri_sites(id),
            name TEXT NOT NULL,
            zone_kind TEXT NOT NULL,
            garment_kind TEXT NOT NULL,
            wearers INTEGER NOT NULL,
            changes_per_day INTEGER NOT NULL,
            operating_days_per_week INTEGER NOT NULL DEFAULT 5,
            unit_price_cents INTEGER NOT NULL,
            pass_threshold_bps INTEGER NOT NULL DEFAULT 9000,
            audit_interval_days INTEGER NOT NULL DEFAULT 30,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_programmes_site
            ON agri_hygiene_programmes(site_id, status, zone_kind);
        CREATE TABLE agri_hygiene_audits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES agri_hygiene_programmes(id),
            audited_on TEXT NOT NULL,
            auditor TEXT NOT NULL,
            checks_total INTEGER NOT NULL,
            checks_passed INTEGER NOT NULL,
            score_bps INTEGER NOT NULL,
            threshold_bps INTEGER NOT NULL,
            result TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            corrective_due_on TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            close_note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (programme_id, audited_on)
        );
        CREATE INDEX idx_agri_audits_programme
            ON agri_hygiene_audits(programme_id, status, audited_on);
        CREATE TABLE agri_peak_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            holding_id INTEGER NOT NULL REFERENCES agri_holdings(id),
            name TEXT NOT NULL,
            season TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            base_daily_pieces INTEGER NOT NULL,
            peak_daily_pieces INTEGER NOT NULL,
            uplift_bps INTEGER NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            forecast_pieces INTEGER NOT NULL DEFAULT 0,
            allocated_pieces INTEGER NOT NULL DEFAULT 0,
            shortfall_pieces INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            planned_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_peak_plans_holding
            ON agri_peak_plans(holding_id, status, period_start);
        CREATE TABLE agri_peak_lines (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES agri_peak_plans(id),
            week_start TEXT NOT NULL,
            forecast_pieces INTEGER NOT NULL,
            allocated_pieces INTEGER NOT NULL DEFAULT 0,
            shortfall_pieces INTEGER NOT NULL DEFAULT 0,
            UNIQUE (plan_id, week_start)
        );
        CREATE INDEX idx_agri_peak_lines_plan
            ON agri_peak_lines(plan_id, week_start);
        CREATE TABLE agri_soil_charges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES agri_sites(id),
            name TEXT NOT NULL,
            surcharge_bps INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            surcharge_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            assessed_on TEXT NOT NULL DEFAULT '',
            assessed_by TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_soil_charges_site
            ON agri_soil_charges(site_id, status);
        CREATE TABLE agri_soil_lines (
            id INTEGER PRIMARY KEY,
            charge_id INTEGER NOT NULL REFERENCES agri_soil_charges(id),
            grade TEXT NOT NULL,
            pieces INTEGER NOT NULL,
            rate_cents INTEGER NOT NULL,
            base_cents INTEGER NOT NULL,
            surcharge_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (charge_id, grade)
        );
        CREATE INDEX idx_agri_soil_lines_charge
            ON agri_soil_lines(charge_id, grade);
        CREATE TABLE agri_accommodation_blocks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES agri_sites(id),
            name TEXT NOT NULL,
            beds INTEGER NOT NULL,
            sets_per_bed INTEGER NOT NULL DEFAULT 1,
            changes_per_week INTEGER NOT NULL DEFAULT 1,
            unit_price_cents INTEGER NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            occupied_bed_weeks INTEGER NOT NULL DEFAULT 0,
            linen_pieces INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_agri_blocks_site
            ON agri_accommodation_blocks(site_id, status);
        CREATE TABLE agri_accommodation_weeks (
            id INTEGER PRIMARY KEY,
            block_id INTEGER NOT NULL
                REFERENCES agri_accommodation_blocks(id),
            week_start TEXT NOT NULL,
            occupied_beds INTEGER NOT NULL,
            linen_pieces INTEGER NOT NULL,
            charge_cents INTEGER NOT NULL,
            UNIQUE (block_id, week_start)
        );
        CREATE INDEX idx_agri_weeks_block
            ON agri_accommodation_weeks(block_id, week_start);
        """,
    ),
)
