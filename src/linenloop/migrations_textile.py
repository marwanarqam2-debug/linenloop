"""Schema migration v35: textile science.

Until now an item's fabric was a free-text label and its wash program a
name; nothing recorded what the cloth actually is or what it can
withstand. This round makes the engineering explicit: versioned fabric
specifications per item (fibre blend, weave, weight, finishes, and the
wash limits the cloth tolerates), wash programmes described by their
chemistry rather than their name, persisted compatibility checks
between the two, laboratory results gated against spec tolerances,
repair-versus-replace assessments, and design-change proposals fed by
field failure modes. Percentages are basis points, pH and colourfastness
grades are tenths, money stays integer USD cents -- no floats in stored
quantities that operators compare exactly.
"""

from __future__ import annotations

TEXTILE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        35,
        """
        CREATE TABLE textile_specs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            item_id INTEGER NOT NULL REFERENCES items(id),
            version INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            weave TEXT NOT NULL,
            gsm INTEGER NOT NULL,
            thread_count INTEGER NOT NULL DEFAULT 0,
            max_temp_c INTEGER NOT NULL,
            ph_min_tenths INTEGER NOT NULL,
            ph_max_tenths INTEGER NOT NULL,
            chlorine_allowed INTEGER NOT NULL DEFAULT 0,
            peroxide_allowed INTEGER NOT NULL DEFAULT 1,
            max_alkali_ml_per_kg INTEGER NOT NULL DEFAULT 0,
            max_duration_minutes INTEGER NOT NULL DEFAULT 60,
            mechanical_limit TEXT NOT NULL DEFAULT 'normal',
            max_shrinkage_bps INTEGER NOT NULL DEFAULT 300,
            min_colourfastness_tenths INTEGER NOT NULL DEFAULT 40,
            min_tensile_newtons INTEGER NOT NULL DEFAULT 200,
            expected_life_washes INTEGER NOT NULL DEFAULT 100,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (item_id, version)
        );
        CREATE INDEX idx_textile_specs_item ON textile_specs(item_id, status, effective_from);
        CREATE TABLE textile_spec_fibres (
            id INTEGER PRIMARY KEY,
            spec_id INTEGER NOT NULL REFERENCES textile_specs(id),
            fibre TEXT NOT NULL,
            percent_bps INTEGER NOT NULL,
            UNIQUE (spec_id, fibre)
        );
        CREATE INDEX idx_textile_fibres_spec ON textile_spec_fibres(spec_id);
        CREATE TABLE textile_spec_finishes (
            id INTEGER PRIMARY KEY,
            spec_id INTEGER NOT NULL REFERENCES textile_specs(id),
            finish TEXT NOT NULL,
            UNIQUE (spec_id, finish)
        );
        CREATE TABLE textile_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            wash_program TEXT NOT NULL,
            temp_c INTEGER NOT NULL,
            ph_tenths INTEGER NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 45,
            mechanical_action TEXT NOT NULL DEFAULT 'normal',
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_textile_programmes_program
            ON textile_programmes(wash_program, status);
        CREATE TABLE textile_programme_chemicals (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES textile_programmes(id),
            chemical_kind TEXT NOT NULL,
            dose_ml_per_kg INTEGER NOT NULL,
            UNIQUE (programme_id, chemical_kind)
        );
        CREATE TABLE textile_compatibility_checks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            spec_id INTEGER NOT NULL REFERENCES textile_specs(id),
            programme_id INTEGER NOT NULL REFERENCES textile_programmes(id),
            verdict TEXT NOT NULL,
            violation_count INTEGER NOT NULL DEFAULT 0,
            worst_severity TEXT NOT NULL DEFAULT 'none',
            checked_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_textile_checks_spec
            ON textile_compatibility_checks(spec_id, checked_on);
        CREATE TABLE textile_compatibility_violations (
            id INTEGER PRIMARY KEY,
            check_id INTEGER NOT NULL REFERENCES textile_compatibility_checks(id),
            rule TEXT NOT NULL,
            severity TEXT NOT NULL,
            observed_value REAL NOT NULL,
            limit_value REAL NOT NULL,
            detail TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_textile_violations_check
            ON textile_compatibility_violations(check_id, severity);
        CREATE TABLE textile_lab_tests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            spec_id INTEGER NOT NULL REFERENCES textile_specs(id),
            batch_id INTEGER REFERENCES wash_batches(id),
            test_kind TEXT NOT NULL,
            tested_on TEXT NOT NULL,
            sample_size INTEGER NOT NULL DEFAULT 1,
            shrinkage_warp_bps INTEGER,
            shrinkage_weft_bps INTEGER,
            colourfastness_tenths INTEGER,
            tensile_newtons INTEGER,
            measured_gsm INTEGER,
            verdict TEXT NOT NULL,
            headroom INTEGER NOT NULL DEFAULT 0,
            lab TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_textile_lab_spec ON textile_lab_tests(spec_id, test_kind, tested_on);
        CREATE INDEX idx_textile_lab_batch ON textile_lab_tests(batch_id);
        CREATE TABLE textile_repair_assessments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            item_id INTEGER NOT NULL REFERENCES items(id),
            piece_id INTEGER REFERENCES pieces(id),
            repair_order_id INTEGER REFERENCES repair_orders(id),
            age_washes INTEGER NOT NULL,
            expected_life_washes INTEGER NOT NULL,
            remaining_washes INTEGER NOT NULL,
            repair_cost_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            discount_bps INTEGER NOT NULL DEFAULT 800,
            washes_per_year INTEGER NOT NULL DEFAULT 52,
            npv_repair_cents INTEGER NOT NULL,
            npv_replace_cents INTEGER NOT NULL,
            saving_cents INTEGER NOT NULL,
            recommendation TEXT NOT NULL,
            assessed_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_textile_assess_item
            ON textile_repair_assessments(item_id, assessed_on);
        CREATE TABLE textile_design_proposals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            item_id INTEGER NOT NULL REFERENCES items(id),
            spec_id INTEGER REFERENCES textile_specs(id),
            title TEXT NOT NULL,
            failure_mode TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed',
            baseline_rate_bps INTEGER NOT NULL,
            target_rate_bps INTEGER NOT NULL,
            measured_rate_bps INTEGER,
            outcome TEXT NOT NULL DEFAULT '',
            owner TEXT NOT NULL DEFAULT '',
            implemented_on TEXT,
            measured_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_textile_proposals_item
            ON textile_design_proposals(item_id, status);
        CREATE TABLE textile_proposal_evidence (
            id INTEGER PRIMARY KEY,
            proposal_id INTEGER NOT NULL REFERENCES textile_design_proposals(id),
            source_kind TEXT NOT NULL,
            source_code TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            observed_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (proposal_id, source_kind, source_code)
        );
        CREATE INDEX idx_textile_evidence_proposal
            ON textile_proposal_evidence(proposal_id);
        """,
    ),
)
