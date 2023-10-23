"""Schema migration v38: tenders, pricing guardrails, variations, ABC.

Commercial depth, persisted rather than spreadsheeted: a tender
opportunity carries its bid/no-bid scores, document checklist,
competitor intel, price build-up and eventual outcome, so win/loss
analysis reads records instead of recollection. Margin bands and the
discount authority matrix are tables, not constants, because who may
approve what changes more often than code should. Contract variations
are dated, approved orders whose lines snapshot old and new par and
price, so applying one is auditable and previewable. Activity-based
costing pools allocate to customers or contracts with the driver
quantities kept beside the allocations, which is what makes exact-cent
reconciliation checkable after the fact. Price experiments link to the
generic experiment registry (``experiments``) and add the price-specific
guardrails -- margin floor, discount cap, breach limit -- that a generic
A/B test must not know about. Money is integer USD cents; percentages
that drive decisions are integer basis points.
"""

from __future__ import annotations

TENDERS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        38,
        """
        CREATE TABLE tender_opportunities (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER REFERENCES customers(id),
            prospect_name TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            sector TEXT NOT NULL DEFAULT 'hotel',
            status TEXT NOT NULL DEFAULT 'identified',
            estimated_annual_value_cents INTEGER NOT NULL DEFAULT 0,
            estimated_pieces INTEGER NOT NULL DEFAULT 0,
            term_months INTEGER NOT NULL DEFAULT 36,
            deadline_on TEXT NOT NULL,
            incumbent TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            owner TEXT NOT NULL DEFAULT '',
            bid_decision TEXT NOT NULL DEFAULT '',
            bid_score_bps INTEGER,
            submitted_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_tenders_status ON tender_opportunities(status, deadline_on);
        CREATE INDEX idx_tenders_customer ON tender_opportunities(customer_id, status);
        CREATE TABLE tender_scores (
            id INTEGER PRIMARY KEY,
            tender_id INTEGER NOT NULL REFERENCES tender_opportunities(id),
            criterion TEXT NOT NULL,
            weight_bps INTEGER NOT NULL,
            score INTEGER NOT NULL,
            rationale TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tender_id, criterion)
        );
        CREATE TABLE tender_documents (
            id INTEGER PRIMARY KEY,
            tender_id INTEGER NOT NULL REFERENCES tender_opportunities(id),
            doc_code TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'form',
            required INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'pending',
            owner TEXT NOT NULL DEFAULT '',
            due_on TEXT,
            completed_on TEXT,
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (tender_id, doc_code)
        );
        CREATE INDEX idx_tender_docs ON tender_documents(tender_id, status);
        CREATE TABLE tender_competitors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            strengths TEXT NOT NULL DEFAULT '',
            weaknesses TEXT NOT NULL DEFAULT '',
            typical_discount_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE tender_competitor_intel (
            id INTEGER PRIMARY KEY,
            tender_id INTEGER NOT NULL REFERENCES tender_opportunities(id),
            competitor_id INTEGER NOT NULL REFERENCES tender_competitors(id),
            estimated_price_cents INTEGER NOT NULL DEFAULT 0,
            confidence_bps INTEGER NOT NULL DEFAULT 5000,
            source TEXT NOT NULL DEFAULT '',
            observed_on TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_tender_intel ON tender_competitor_intel(tender_id, competitor_id);
        CREATE TABLE tender_outcomes (
            id INTEGER PRIMARY KEY,
            tender_id INTEGER NOT NULL UNIQUE REFERENCES tender_opportunities(id),
            outcome TEXT NOT NULL,
            winning_competitor_id INTEGER REFERENCES tender_competitors(id),
            our_price_cents INTEGER NOT NULL DEFAULT 0,
            winning_price_cents INTEGER NOT NULL DEFAULT 0,
            margin_bps INTEGER,
            reasons TEXT NOT NULL DEFAULT '',
            lessons TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE tender_price_buildups (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            tender_id INTEGER NOT NULL REFERENCES tender_opportunities(id),
            status TEXT NOT NULL DEFAULT 'draft',
            contingency_bps INTEGER NOT NULL DEFAULT 0,
            target_margin_bps INTEGER NOT NULL DEFAULT 2000,
            discount_bps INTEGER NOT NULL DEFAULT 0,
            annual_cost_cents INTEGER NOT NULL DEFAULT 0,
            contingency_cents INTEGER NOT NULL DEFAULT 0,
            price_before_discount_cents INTEGER NOT NULL DEFAULT 0,
            discount_cents INTEGER NOT NULL DEFAULT 0,
            annual_price_cents INTEGER NOT NULL DEFAULT 0,
            margin_bps INTEGER,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finalised_at TEXT
        );
        CREATE INDEX idx_buildups_tender ON tender_price_buildups(tender_id, status);
        CREATE TABLE tender_cost_lines (
            id INTEGER PRIMARY KEY,
            buildup_id INTEGER NOT NULL REFERENCES tender_price_buildups(id),
            driver TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL,
            unit_cost_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            UNIQUE (buildup_id, driver, description)
        );
        CREATE TABLE margin_bands (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            min_margin_bps INTEGER NOT NULL,
            max_margin_bps INTEGER NOT NULL,
            approver_role TEXT NOT NULL,
            max_discount_bps INTEGER NOT NULL DEFAULT 0,
            requires_second INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE discount_authorities (
            id INTEGER PRIMARY KEY,
            role TEXT NOT NULL UNIQUE,
            max_discount_bps INTEGER NOT NULL,
            max_value_cents INTEGER NOT NULL DEFAULT 0,
            min_margin_bps INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE quote_approvals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            subject_kind TEXT NOT NULL,
            subject_code TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            revenue_cents INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            margin_bps INTEGER NOT NULL,
            discount_bps INTEGER NOT NULL DEFAULT 0,
            band_code TEXT NOT NULL DEFAULT '',
            required_role TEXT NOT NULL DEFAULT '',
            exception_required INTEGER NOT NULL DEFAULT 0,
            exception_reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            requested_by TEXT NOT NULL,
            requester_role TEXT NOT NULL DEFAULT 'rep',
            first_approver TEXT NOT NULL DEFAULT '',
            second_approver TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            decided_at TEXT
        );
        CREATE INDEX idx_quotes_status ON quote_approvals(status, created_at);
        CREATE TABLE contract_variations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            kind TEXT NOT NULL DEFAULT 'mixed',
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            effective_from TEXT NOT NULL,
            monthly_delta_cents INTEGER NOT NULL DEFAULT 0,
            one_off_cents INTEGER NOT NULL DEFAULT 0,
            new_minimum_charge_cents INTEGER,
            new_ends_on TEXT,
            requested_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            applied_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_variations_contract ON contract_variations(contract_id, status);
        CREATE TABLE contract_variation_lines (
            id INTEGER PRIMARY KEY,
            variation_id INTEGER NOT NULL REFERENCES contract_variations(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            old_par_level INTEGER NOT NULL,
            new_par_level INTEGER NOT NULL,
            old_rental_cents INTEGER,
            new_rental_cents INTEGER,
            UNIQUE (variation_id, item_id)
        );
        CREATE TABLE price_experiments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            experiment_id INTEGER NOT NULL UNIQUE REFERENCES experiments(id),
            control_card_id INTEGER NOT NULL REFERENCES rate_cards(id),
            treatment_card_id INTEGER NOT NULL REFERENCES rate_cards(id),
            item_id INTEGER REFERENCES items(id),
            unit_cost_cents INTEGER NOT NULL,
            margin_floor_bps INTEGER NOT NULL DEFAULT 1500,
            max_discount_bps INTEGER NOT NULL DEFAULT 1000,
            min_observations_per_arm INTEGER NOT NULL DEFAULT 5,
            max_guardrail_breaches INTEGER NOT NULL DEFAULT 1,
            max_revenue_drop_bps INTEGER NOT NULL DEFAULT 500,
            status TEXT NOT NULL DEFAULT 'draft',
            decision TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT,
            ended_at TEXT
        );
        CREATE TABLE price_experiment_observations (
            id INTEGER PRIMARY KEY,
            price_experiment_id INTEGER NOT NULL REFERENCES price_experiments(id),
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            variant TEXT NOT NULL,
            revenue_cents INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            pieces INTEGER NOT NULL,
            margin_bps INTEGER NOT NULL,
            breach INTEGER NOT NULL DEFAULT 0,
            observed_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_price_exp_obs
            ON price_experiment_observations(price_experiment_id, variant);
        CREATE TABLE abc_cost_pools (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            driver_kind TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL
        );
        CREATE TABLE abc_driver_quantities (
            id INTEGER PRIMARY KEY,
            pool_id INTEGER NOT NULL REFERENCES abc_cost_pools(id),
            subject_kind TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            quantity INTEGER NOT NULL,
            UNIQUE (pool_id, subject_kind, customer_id, contract_id)
        );
        CREATE INDEX idx_abc_drivers_pool ON abc_driver_quantities(pool_id);
        CREATE TABLE abc_allocations (
            id INTEGER PRIMARY KEY,
            pool_id INTEGER NOT NULL REFERENCES abc_cost_pools(id),
            subject_kind TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            quantity INTEGER NOT NULL,
            allocated_cents INTEGER NOT NULL,
            UNIQUE (pool_id, subject_kind, customer_id, contract_id)
        );
        CREATE INDEX idx_abc_alloc_pool ON abc_allocations(pool_id);
        CREATE INDEX idx_abc_alloc_customer ON abc_allocations(customer_id);
        """,
    ),
)
