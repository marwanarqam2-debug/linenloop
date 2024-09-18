"""Schema migration v48: ESG reporting (sustainability II).

This round reports on emissions the plant already records -- batch
metering quantities and operator-entered emission factors from the
sustainability round -- and never re-records them. What it adds is
the reporting layer an assurer asks for: report definitions with an
explicit boundary and scope set, generated reports whose lines
snapshot the factor (value, source, effective date) behind every
figure, restatements as new versions that supersede rather than
overwrite, evidence packs whose manifest hashes the underlying
records, customer statements that allocate a report total exactly,
science-based targets with a stated pathway, assurance findings
with management responses, and a disclosure checklist with sign-off.

All emission figures are integer milli-grams CO2e. Unfactored and
uncategorised quantities are stored and named on the report, never
folded into a total as zero.
"""

from __future__ import annotations

ESG_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        48,
        """
        CREATE TABLE esg_report_definitions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            framework TEXT NOT NULL,
            boundary_approach TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            included_scopes TEXT NOT NULL,
            methodology TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE esg_scope_mappings (
            id INTEGER PRIMARY KEY,
            utility_kind TEXT NOT NULL,
            scope INTEGER NOT NULL,
            category TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            rationale TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (utility_kind, effective_from)
        );
        CREATE TABLE esg_reports (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            definition_id INTEGER NOT NULL REFERENCES esg_report_definitions(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            version INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            supersedes_id INTEGER REFERENCES esg_reports(id),
            restatement_reason TEXT NOT NULL DEFAULT '',
            scope1_grams_milli INTEGER NOT NULL DEFAULT 0,
            scope2_grams_milli INTEGER NOT NULL DEFAULT 0,
            scope3_grams_milli INTEGER NOT NULL DEFAULT 0,
            total_grams_milli INTEGER NOT NULL DEFAULT 0,
            excluded_grams_milli INTEGER NOT NULL DEFAULT 0,
            uncategorised_grams_milli INTEGER NOT NULL DEFAULT 0,
            unfactored_kinds TEXT NOT NULL DEFAULT '',
            load_grams INTEGER NOT NULL DEFAULT 0,
            batches INTEGER NOT NULL DEFAULT 0,
            intensity_grams_milli_per_kg INTEGER,
            disposal_grams INTEGER NOT NULL DEFAULT 0,
            disposal_diversion_bps INTEGER,
            generated_by TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            UNIQUE (definition_id, period_start, period_end, version)
        );
        CREATE INDEX idx_esg_reports_definition
            ON esg_reports(definition_id, period_start, version);
        CREATE TABLE esg_report_lines (
            id INTEGER PRIMARY KEY,
            report_id INTEGER NOT NULL REFERENCES esg_reports(id),
            scope INTEGER NOT NULL,
            category TEXT NOT NULL,
            utility_kind TEXT NOT NULL,
            quantity_milli INTEGER NOT NULL,
            grams_milli INTEGER NOT NULL,
            factor_grams_per_unit INTEGER,
            factor_source TEXT NOT NULL DEFAULT '',
            factor_effective_from TEXT NOT NULL DEFAULT '',
            metering_rows INTEGER NOT NULL,
            included INTEGER NOT NULL DEFAULT 1
        );
        CREATE INDEX idx_esg_report_lines ON esg_report_lines(report_id, scope);
        CREATE TABLE esg_evidence_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            report_id INTEGER NOT NULL REFERENCES esg_reports(id),
            status TEXT NOT NULL DEFAULT 'open',
            manifest_hash TEXT NOT NULL DEFAULT '',
            items_count INTEGER NOT NULL DEFAULT 0,
            complete INTEGER NOT NULL DEFAULT 0,
            gaps TEXT NOT NULL DEFAULT '',
            waiver_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            sealed_by TEXT NOT NULL DEFAULT '',
            sealed_on TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE esg_evidence_items (
            id INTEGER PRIMARY KEY,
            pack_id INTEGER NOT NULL REFERENCES esg_evidence_packs(id),
            kind TEXT NOT NULL,
            reference_id INTEGER NOT NULL,
            reference_code TEXT NOT NULL DEFAULT '',
            sha256 TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            UNIQUE (pack_id, kind, reference_id)
        );
        CREATE INDEX idx_esg_evidence_items ON esg_evidence_items(pack_id, kind);
        CREATE TABLE esg_statement_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            report_id INTEGER NOT NULL UNIQUE REFERENCES esg_reports(id),
            basis TEXT NOT NULL,
            total_grams_milli INTEGER NOT NULL,
            allocated_grams_milli INTEGER NOT NULL,
            customers INTEGER NOT NULL,
            methodology TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE esg_customer_statements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            run_id INTEGER NOT NULL REFERENCES esg_statement_runs(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            weight_grams INTEGER NOT NULL,
            share_bps INTEGER NOT NULL,
            allocated_grams_milli INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'issued',
            created_at TEXT NOT NULL,
            UNIQUE (run_id, customer_id)
        );
        CREATE TABLE esg_targets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            included_scopes TEXT NOT NULL,
            base_year INTEGER NOT NULL,
            base_grams_milli INTEGER NOT NULL,
            base_source TEXT NOT NULL,
            target_year INTEGER NOT NULL,
            reduction_bps INTEGER NOT NULL,
            target_grams_milli INTEGER NOT NULL,
            pathway TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE esg_target_progress (
            id INTEGER PRIMARY KEY,
            target_id INTEGER NOT NULL REFERENCES esg_targets(id),
            year INTEGER NOT NULL,
            actual_grams_milli INTEGER NOT NULL,
            source TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (target_id, year)
        );
        CREATE TABLE esg_assurance_findings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            report_id INTEGER NOT NULL REFERENCES esg_reports(id),
            severity TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            detail TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            raised_by TEXT NOT NULL,
            raised_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            closure_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_esg_findings_report ON esg_assurance_findings(report_id, status);
        CREATE TABLE esg_finding_responses (
            id INTEGER PRIMARY KEY,
            finding_id INTEGER NOT NULL REFERENCES esg_assurance_findings(id),
            responder TEXT NOT NULL,
            response TEXT NOT NULL,
            action_plan TEXT NOT NULL,
            due_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE esg_disclosure_items (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            definition_id INTEGER NOT NULL REFERENCES esg_report_definitions(id),
            framework_ref TEXT NOT NULL,
            requirement TEXT NOT NULL,
            guidance TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE esg_disclosure_assessments (
            id INTEGER PRIMARY KEY,
            report_id INTEGER NOT NULL REFERENCES esg_reports(id),
            item_id INTEGER NOT NULL REFERENCES esg_disclosure_items(id),
            status TEXT NOT NULL DEFAULT 'not_started',
            evidence_note TEXT NOT NULL DEFAULT '',
            assessed_by TEXT NOT NULL DEFAULT '',
            assessed_on TEXT NOT NULL DEFAULT '',
            signoff_status TEXT NOT NULL DEFAULT 'pending',
            signed_by TEXT NOT NULL DEFAULT '',
            signed_on TEXT NOT NULL DEFAULT '',
            rejection_reason TEXT NOT NULL DEFAULT '',
            UNIQUE (report_id, item_id)
        );
        """,
    ),
)
