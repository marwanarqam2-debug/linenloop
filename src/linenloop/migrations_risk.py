"""Schema migration v33: risk, continuity, insurance, audit, compliance.

The register (``risk_entries``/``risk_controls``/``risk_reviews`` plus
per-category ``risk_appetite``) records inherent and residual
likelihood x impact scoring with named owners and review dates.
``bcp_*`` holds continuity plans per plant/process, their dependencies,
exercise records and exercise findings. ``insurance_policies`` and
``corporate_insurance_claims`` are the company's own cover and claims
against it -- deliberately separate from the customer loss ``claims``
table, which tracks recovery owed to customers. ``audit_*`` manages
internal/external audit engagements and their findings through
management response to verified closure. ``compliance_*`` is a generic
obligations calendar: obligations generate dated occurrences, and
evidence is metadata only (filename, hash, size, storage reference),
never file content. All money is USD cents.
"""

from __future__ import annotations

RISK_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        33,
        """
        CREATE TABLE risk_entries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            cause TEXT NOT NULL DEFAULT '',
            consequence TEXT NOT NULL DEFAULT '',
            owner_staff_id INTEGER REFERENCES staff(id),
            plant_id INTEGER REFERENCES plants(id),
            incident_id INTEGER REFERENCES incidents(id),
            inherent_likelihood INTEGER NOT NULL,
            inherent_impact INTEGER NOT NULL,
            residual_likelihood INTEGER NOT NULL,
            residual_impact INTEGER NOT NULL,
            treatment TEXT NOT NULL DEFAULT 'mitigate',
            status TEXT NOT NULL DEFAULT 'open',
            identified_on TEXT NOT NULL,
            review_due_on TEXT NOT NULL,
            last_reviewed_on TEXT,
            closed_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_risk_entries_status ON risk_entries(status, category, review_due_on);
        CREATE INDEX idx_risk_entries_owner ON risk_entries(owner_staff_id, status);
        CREATE TABLE risk_appetite (
            category TEXT PRIMARY KEY,
            max_residual_score INTEGER NOT NULL,
            actor TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE risk_controls (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            risk_id INTEGER NOT NULL REFERENCES risk_entries(id),
            kind TEXT NOT NULL,
            description TEXT NOT NULL,
            owner_staff_id INTEGER REFERENCES staff(id),
            corrective_action_id INTEGER REFERENCES corrective_actions(id),
            effectiveness INTEGER NOT NULL DEFAULT 3,
            status TEXT NOT NULL DEFAULT 'planned',
            test_due_on TEXT,
            last_tested_on TEXT,
            last_test_result TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_risk_controls_risk ON risk_controls(risk_id, status);
        CREATE TABLE risk_reviews (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            risk_id INTEGER NOT NULL REFERENCES risk_entries(id),
            reviewed_on TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            inherent_score INTEGER NOT NULL,
            residual_score INTEGER NOT NULL,
            outcome TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            next_review_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_risk_reviews_risk ON risk_reviews(risk_id, reviewed_on);
        CREATE TABLE bcp_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            process TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            owner_staff_id INTEGER REFERENCES staff(id),
            version_label TEXT NOT NULL DEFAULT '1',
            rto_minutes INTEGER NOT NULL,
            rpo_minutes INTEGER NOT NULL DEFAULT 0,
            max_tolerable_downtime_minutes INTEGER NOT NULL DEFAULT 0,
            activation_criteria TEXT NOT NULL DEFAULT '',
            recovery_strategy TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            last_reviewed_on TEXT,
            review_due_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_bcp_plans_status ON bcp_plans(status, review_due_on);
        CREATE TABLE bcp_dependencies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plan_id INTEGER NOT NULL REFERENCES bcp_plans(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            dependency_plan_id INTEGER REFERENCES bcp_plans(id),
            criticality TEXT NOT NULL DEFAULT 'important',
            workaround TEXT NOT NULL DEFAULT '',
            recovery_minutes INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_bcp_dependencies_plan ON bcp_dependencies(plan_id, criticality);
        CREATE TABLE bcp_exercises (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plan_id INTEGER NOT NULL REFERENCES bcp_plans(id),
            kind TEXT NOT NULL,
            scheduled_on TEXT NOT NULL,
            conducted_on TEXT,
            status TEXT NOT NULL DEFAULT 'planned',
            result TEXT NOT NULL DEFAULT '',
            participants INTEGER NOT NULL DEFAULT 0,
            achieved_rto_minutes INTEGER,
            summary TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_bcp_exercises_plan ON bcp_exercises(plan_id, scheduled_on);
        CREATE TABLE bcp_findings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            exercise_id INTEGER NOT NULL REFERENCES bcp_exercises(id),
            severity TEXT NOT NULL,
            description TEXT NOT NULL,
            owner_staff_id INTEGER REFERENCES staff(id),
            corrective_action_id INTEGER REFERENCES corrective_actions(id),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            resolved_on TEXT,
            resolved_by TEXT NOT NULL DEFAULT '',
            verified_by TEXT NOT NULL DEFAULT '',
            verified_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_bcp_findings_status ON bcp_findings(status, due_on);
        CREATE TABLE insurance_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            insurer TEXT NOT NULL,
            policy_number TEXT NOT NULL DEFAULT '',
            broker TEXT NOT NULL DEFAULT '',
            plant_id INTEGER REFERENCES plants(id),
            cover_limit_cents INTEGER NOT NULL,
            excess_cents INTEGER NOT NULL DEFAULT 0,
            premium_cents INTEGER NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            renewal_due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            renewed_from_id INTEGER REFERENCES insurance_policies(id),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_insurance_policies_status ON insurance_policies(status, ends_on);
        CREATE TABLE corporate_insurance_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            policy_id INTEGER NOT NULL REFERENCES insurance_policies(id),
            incident_id INTEGER REFERENCES incidents(id),
            fixed_asset_id INTEGER REFERENCES fixed_assets(id),
            kind TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            occurred_on TEXT NOT NULL,
            reported_on TEXT,
            insurer_reference TEXT NOT NULL DEFAULT '',
            claimed_cents INTEGER NOT NULL,
            reserve_cents INTEGER NOT NULL DEFAULT 0,
            paid_cents INTEGER NOT NULL DEFAULT 0,
            recovered_cents INTEGER NOT NULL DEFAULT 0,
            excess_applied_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'opened',
            closed_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_corp_claims_policy ON corporate_insurance_claims(policy_id, status);
        CREATE INDEX idx_corp_claims_occurred ON corporate_insurance_claims(occurred_on, kind);
        CREATE TABLE audit_engagements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT '',
            auditor TEXT NOT NULL DEFAULT '',
            lead_staff_id INTEGER REFERENCES staff(id),
            plant_id INTEGER REFERENCES plants(id),
            planned_start_on TEXT NOT NULL,
            planned_end_on TEXT NOT NULL,
            actual_start_on TEXT,
            actual_end_on TEXT,
            report_reference TEXT NOT NULL DEFAULT '',
            overall_opinion TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_audit_engagements_status ON audit_engagements(status, planned_start_on);
        CREATE TABLE audit_findings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            engagement_id INTEGER NOT NULL REFERENCES audit_engagements(id),
            severity TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'operational',
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            recommendation TEXT NOT NULL DEFAULT '',
            owner_staff_id INTEGER REFERENCES staff(id),
            corrective_action_id INTEGER REFERENCES corrective_actions(id),
            repeat_of_id INTEGER REFERENCES audit_findings(id),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            management_response TEXT NOT NULL DEFAULT '',
            response_by TEXT NOT NULL DEFAULT '',
            response_on TEXT,
            verified_by TEXT NOT NULL DEFAULT '',
            verified_on TEXT,
            verification_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_audit_findings_status ON audit_findings(status, severity, due_on);
        CREATE INDEX idx_audit_findings_engagement ON audit_findings(engagement_id, status);
        CREATE TABLE compliance_obligations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            source_reference TEXT NOT NULL DEFAULT '',
            owner_staff_id INTEGER REFERENCES staff(id),
            plant_id INTEGER REFERENCES plants(id),
            frequency TEXT NOT NULL,
            first_due_on TEXT NOT NULL,
            lead_days INTEGER NOT NULL DEFAULT 14,
            evidence_required INTEGER NOT NULL DEFAULT 1,
            attestation_required INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_compliance_obligations_status
            ON compliance_obligations(status, frequency);
        CREATE TABLE compliance_occurrences (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            obligation_id INTEGER NOT NULL REFERENCES compliance_obligations(id),
            due_on TEXT NOT NULL,
            period_start_on TEXT NOT NULL,
            period_end_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            attestation TEXT NOT NULL DEFAULT '',
            attested_by TEXT NOT NULL DEFAULT '',
            attested_on TEXT,
            waived_reason TEXT NOT NULL DEFAULT '',
            waived_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (obligation_id, due_on)
        );
        CREATE INDEX idx_compliance_occurrences_due
            ON compliance_occurrences(status, due_on);
        CREATE TABLE compliance_evidence (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            occurrence_id INTEGER NOT NULL REFERENCES compliance_occurrences(id),
            filename TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            media_type TEXT NOT NULL DEFAULT '',
            storage_reference TEXT NOT NULL DEFAULT '',
            generated_document_id INTEGER REFERENCES generated_documents(id),
            captured_on TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_compliance_evidence_occurrence
            ON compliance_evidence(occurrence_id, captured_on);
        """,
    ),
)
