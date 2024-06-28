"""Schema migration v46: care & education vertical.

Residents and students are synthetic codes only -- no names or other
personal data is stored. Money is USD integer cents; splits store
both shares beside the basis points they were derived at so a charge
re-derives exactly. Locker pickup codes are stored only as SHA-256
hashes. Collector, witness and actor references are attribution for
the audit trail, not authentication (see docs/care-education.md).
"""

from __future__ import annotations

CAREEDU_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        46,
        """
        CREATE TABLE careedu_institutions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            safeguarding_required INTEGER NOT NULL,
            retention_days INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_houses (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            capacity_people INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_people (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            house_id INTEGER REFERENCES careedu_houses(id),
            kind TEXT NOT NULL,
            room_code TEXT NOT NULL DEFAULT '',
            billing_mode TEXT NOT NULL,
            split_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            joined_on TEXT NOT NULL,
            left_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_bags (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES careedu_people(id),
            kind TEXT NOT NULL,
            segregation TEXT NOT NULL,
            capacity_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'in_service',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_garments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES careedu_people(id),
            bag_id INTEGER REFERENCES careedu_bags(id),
            item_id INTEGER REFERENCES items(id),
            category TEXT NOT NULL,
            label_code TEXT NOT NULL UNIQUE,
            replacement_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'registered',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_segregation_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            segregation TEXT NOT NULL,
            wash_program TEXT NOT NULL,
            max_load_grams INTEGER NOT NULL,
            double_bag_required INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (institution_id, segregation)
        );
        CREATE TABLE careedu_collections (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            person_id INTEGER REFERENCES careedu_people(id),
            bag_id INTEGER REFERENCES careedu_bags(id),
            segregation TEXT NOT NULL,
            pieces INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL,
            double_bagged INTEGER NOT NULL,
            collected_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'collected',
            returned_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_collection_items (
            id INTEGER PRIMARY KEY,
            collection_id INTEGER NOT NULL REFERENCES careedu_collections(id),
            garment_id INTEGER REFERENCES careedu_garments(id),
            category TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            segregation TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_collectors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            person_id INTEGER REFERENCES careedu_people(id),
            collector_ref TEXT NOT NULL,
            relationship TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            revoked_on TEXT,
            revoke_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_handovers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            collection_id INTEGER NOT NULL REFERENCES careedu_collections(id),
            collector_id INTEGER NOT NULL REFERENCES careedu_collectors(id),
            witness_ref TEXT NOT NULL,
            pieces_returned INTEGER NOT NULL,
            handed_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'completed',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_access_log (
            id INTEGER PRIMARY KEY,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            person_id INTEGER REFERENCES careedu_people(id),
            action TEXT NOT NULL,
            reason TEXT NOT NULL,
            occurred_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_terms (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            demand_bps INTEGER NOT NULL,
            par_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_par_levels (
            id INTEGER PRIMARY KEY,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            base_par INTEGER NOT NULL,
            min_par INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (institution_id, item_id)
        );
        CREATE TABLE careedu_demand_profiles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            kind TEXT NOT NULL,
            pieces_per_person_week INTEGER NOT NULL,
            sports_kits_per_week INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            name TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            credits_per_period INTEGER NOT NULL,
            period_days INTEGER NOT NULL,
            rollover_cap INTEGER NOT NULL,
            overage_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_subscriptions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES careedu_people(id),
            plan_id INTEGER NOT NULL REFERENCES careedu_plans(id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_credit_ledger (
            id INTEGER PRIMARY KEY,
            subscription_id INTEGER NOT NULL REFERENCES careedu_subscriptions(id),
            kind TEXT NOT NULL,
            credits INTEGER NOT NULL,
            occurred_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_lockers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            location TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'available',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_drops (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            person_id INTEGER NOT NULL REFERENCES careedu_people(id),
            subscription_id INTEGER REFERENCES careedu_subscriptions(id),
            locker_id INTEGER NOT NULL REFERENCES careedu_lockers(id),
            dropped_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'dropped',
            pickup_code_hash TEXT NOT NULL,
            picked_up_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_lost_property (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            person_id INTEGER REFERENCES careedu_people(id),
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            found_on TEXT NOT NULL,
            retention_until TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'held',
            claimed_by_collector_id INTEGER REFERENCES careedu_collectors(id),
            witness_ref TEXT NOT NULL DEFAULT '',
            disposed_on TEXT,
            disposal_method TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE careedu_charges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            institution_id INTEGER NOT NULL REFERENCES careedu_institutions(id),
            person_id INTEGER NOT NULL REFERENCES careedu_people(id),
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            person_cents INTEGER NOT NULL,
            institution_cents INTEGER NOT NULL,
            split_bps INTEGER NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            settled_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_careedu_people_inst ON careedu_people(institution_id, status, code);
        CREATE INDEX idx_careedu_collections_inst
            ON careedu_collections(institution_id, status, due_on);
        CREATE INDEX idx_careedu_terms_inst ON careedu_terms(institution_id, starts_on, ends_on);
        CREATE INDEX idx_careedu_ledger_sub ON careedu_credit_ledger(subscription_id, id);
        CREATE INDEX idx_careedu_charges_person ON careedu_charges(person_id, status, period_start);
        CREATE INDEX idx_careedu_lost_inst
            ON careedu_lost_property(institution_id, status, retention_until);
        CREATE INDEX idx_careedu_access_inst ON careedu_access_log(institution_id, occurred_on, id);
        """,
    ),
)
