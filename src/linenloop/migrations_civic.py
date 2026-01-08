"""Schema migration v65: civic -- public sector laundry.

Councils and housing associations do not buy laundry the way hotels
do. This round adds the records behind public work: framework
agreements with a ceiling and the call-offs drawn against it,
social housing linen programmes (void turnarounds and tenancy
packs charged at snapshot unit prices), procurement framework lots
with weighted price/quality/social-value bid scoring and a
second-person award, service credits computed from public KPI
measurements against a floor and a cap, freedom-of-information
style disclosure packs whose page metadata reconciles item by
item, and budget-year spend tracking with exact category
allocations, commitments, actuals and credits.

Money is integer USD cents and ratios, scores and weights are
basis points throughout. Authorities, landlords, properties,
tenancies, bidders and documents are coded strings validated in
the domain, not foreign keys and never personal data: these tables
stay self-contained so a call-off or a disclosure pack survives
independently of the operational records it summarises, exactly as
a council report would.
"""

from __future__ import annotations

CIVIC_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        65,
        """
        CREATE TABLE civic_budget_years (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            authority_code TEXT NOT NULL,
            label TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            budget_cents INTEGER NOT NULL,
            committed_cents INTEGER NOT NULL DEFAULT 0,
            spent_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_budget_years_authority
            ON civic_budget_years(authority_code, starts_on, ends_on);
        CREATE TABLE civic_frameworks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            authority_code TEXT NOT NULL,
            authority_kind TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            ceiling_cents INTEGER NOT NULL,
            committed_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_frameworks_authority
            ON civic_frameworks(authority_code, status, ends_on);
        CREATE TABLE civic_calloffs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            framework_id INTEGER NOT NULL REFERENCES civic_frameworks(id),
            budget_year_id INTEGER REFERENCES civic_budget_years(id),
            title TEXT NOT NULL,
            service_kind TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            value_cents INTEGER NOT NULL,
            delivered_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            activated_on TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_calloffs_framework
            ON civic_calloffs(framework_id, status, starts_on);
        CREATE INDEX idx_civic_calloffs_budget
            ON civic_calloffs(budget_year_id, status);
        CREATE TABLE civic_calloff_lines (
            id INTEGER PRIMARY KEY,
            calloff_id INTEGER NOT NULL REFERENCES civic_calloffs(id),
            item_code TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL DEFAULT 0,
            line_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (calloff_id, item_code)
        );
        CREATE INDEX idx_civic_calloff_lines_calloff
            ON civic_calloff_lines(calloff_id);
        CREATE TABLE civic_housing_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            landlord_code TEXT NOT NULL,
            framework_id INTEGER REFERENCES civic_frameworks(id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            homes_count INTEGER NOT NULL,
            pack_unit_cents INTEGER NOT NULL DEFAULT 0,
            void_unit_cents INTEGER NOT NULL DEFAULT 0,
            packs_issued INTEGER NOT NULL DEFAULT 0,
            voids_completed INTEGER NOT NULL DEFAULT 0,
            charged_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_programmes_landlord
            ON civic_housing_programmes(landlord_code, status, ends_on);
        CREATE TABLE civic_voids (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES civic_housing_programmes(id),
            property_code TEXT NOT NULL,
            void_on TEXT NOT NULL,
            started_on TEXT NOT NULL DEFAULT '',
            ready_on TEXT NOT NULL DEFAULT '',
            relet_on TEXT NOT NULL DEFAULT '',
            turnaround_days INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'notified',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_voids_programme
            ON civic_voids(programme_id, status, void_on);
        CREATE INDEX idx_civic_voids_property
            ON civic_voids(property_code, status);
        CREATE TABLE civic_tenancy_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES civic_housing_programmes(id),
            property_code TEXT NOT NULL,
            tenancy_code TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            items_count INTEGER NOT NULL,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            refund_cents INTEGER NOT NULL DEFAULT 0,
            closed_on TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'issued',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_packs_programme
            ON civic_tenancy_packs(programme_id, status, issued_on);
        CREATE INDEX idx_civic_packs_tenancy
            ON civic_tenancy_packs(tenancy_code, status);
        CREATE TABLE civic_lots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            authority_code TEXT NOT NULL,
            framework_id INTEGER REFERENCES civic_frameworks(id),
            category TEXT NOT NULL,
            estimated_cents INTEGER NOT NULL,
            price_weight_bps INTEGER NOT NULL,
            quality_weight_bps INTEGER NOT NULL DEFAULT 0,
            social_weight_bps INTEGER NOT NULL DEFAULT 0,
            closes_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            evaluated_on TEXT NOT NULL DEFAULT '',
            awarded_bid_code TEXT NOT NULL DEFAULT '',
            awarded_cents INTEGER NOT NULL DEFAULT 0,
            awarded_by TEXT NOT NULL DEFAULT '',
            awarded_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_lots_authority
            ON civic_lots(authority_code, status, closes_on);
        CREATE TABLE civic_bids (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES civic_lots(id),
            bidder_code TEXT NOT NULL,
            bidder_name TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            quality_bps INTEGER NOT NULL DEFAULT 0,
            social_bps INTEGER NOT NULL DEFAULT 0,
            submitted_on TEXT NOT NULL,
            price_score_bps INTEGER NOT NULL DEFAULT 0,
            total_score_bps INTEGER NOT NULL DEFAULT 0,
            rank_no INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'submitted',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_bids_lot
            ON civic_bids(lot_id, status, rank_no);
        CREATE INDEX idx_civic_bids_bidder
            ON civic_bids(bidder_code, status);
        CREATE TABLE civic_kpis (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            framework_id INTEGER NOT NULL REFERENCES civic_frameworks(id),
            name TEXT NOT NULL,
            metric_kind TEXT NOT NULL,
            target_bps INTEGER NOT NULL,
            floor_bps INTEGER NOT NULL DEFAULT 0,
            max_credit_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_kpis_framework
            ON civic_kpis(framework_id, status);
        CREATE TABLE civic_kpi_periods (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kpi_id INTEGER NOT NULL REFERENCES civic_kpis(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            numerator_count INTEGER NOT NULL,
            denominator_count INTEGER NOT NULL,
            measured_bps INTEGER NOT NULL DEFAULT 0,
            shortfall_bps INTEGER NOT NULL DEFAULT 0,
            credit_bps INTEGER NOT NULL DEFAULT 0,
            period_charge_cents INTEGER NOT NULL DEFAULT 0,
            credit_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recorded',
            recorded_by TEXT NOT NULL,
            recorded_on TEXT NOT NULL,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (kpi_id, period_start, period_end)
        );
        CREATE INDEX idx_civic_kpi_periods_kpi
            ON civic_kpi_periods(kpi_id, status, period_end);
        CREATE TABLE civic_disclosures (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            authority_code TEXT NOT NULL,
            requester_ref TEXT NOT NULL,
            subject TEXT NOT NULL,
            received_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'received',
            total_pages INTEGER NOT NULL DEFAULT 0,
            released_pages INTEGER NOT NULL DEFAULT 0,
            redacted_pages INTEGER NOT NULL DEFAULT 0,
            withheld_pages INTEGER NOT NULL DEFAULT 0,
            release_bps INTEGER NOT NULL DEFAULT 0,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            refusal_ground TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_disclosures_authority
            ON civic_disclosures(authority_code, status, due_on);
        CREATE TABLE civic_disclosure_items (
            id INTEGER PRIMARY KEY,
            disclosure_id INTEGER NOT NULL REFERENCES civic_disclosures(id),
            document_code TEXT NOT NULL,
            title TEXT NOT NULL,
            classification TEXT NOT NULL,
            pages INTEGER NOT NULL,
            exemption TEXT NOT NULL DEFAULT '',
            UNIQUE (disclosure_id, document_code)
        );
        CREATE INDEX idx_civic_disclosure_items_pack
            ON civic_disclosure_items(disclosure_id, classification);
        CREATE TABLE civic_budget_allocations (
            id INTEGER PRIMARY KEY,
            budget_year_id INTEGER NOT NULL REFERENCES civic_budget_years(id),
            category TEXT NOT NULL,
            share_bps INTEGER NOT NULL,
            allocated_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (budget_year_id, category)
        );
        CREATE INDEX idx_civic_allocations_budget
            ON civic_budget_allocations(budget_year_id, category);
        CREATE TABLE civic_spend_entries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            budget_year_id INTEGER NOT NULL REFERENCES civic_budget_years(id),
            framework_id INTEGER REFERENCES civic_frameworks(id),
            category TEXT NOT NULL,
            entry_kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            entry_on TEXT NOT NULL,
            reference_code TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_civic_spend_budget
            ON civic_spend_entries(budget_year_id, entry_kind, entry_on);
        CREATE INDEX idx_civic_spend_framework
            ON civic_spend_entries(framework_id, entry_kind);
        """,
    ),
)
