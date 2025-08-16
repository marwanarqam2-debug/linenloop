"""Schema migration v60: pharma and cleanroom garment services.

A cleanroom laundry sells evidence as much as garments: which grade a
set was prepared for, who was qualified to gown into it, what dose a
sterilisation batch actually received, and who -- a second person --
released it. This round records that chain. Grades carry integer
particle and microbial limits; programmes bind a customer, plant and
grade to a garment set, a change-frequency rule and a price per set
in integer USD cents; gowning qualifications are earned by
consecutive passing attempts per synthetic operator code; batches
carry a target dose window in deci-kGy (250 is 25.0 kGy, so dose
arithmetic stays exact), dosimeter readings, bioburden/endotoxin
results against integer limits, out-of-spec investigations, and a
release gate no single actor can satisfy alone. Validation
protocols (IQ/OQ/PQ), deviations and CAPA actions close the loop.

Nothing here charges a customer: a released batch's total is what
the programme price obliges, for invoicing elsewhere. Operator,
assessor, lab and owner fields are synthetic codes, never names.
"""

from __future__ import annotations

PHARMA_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        60,
        """
        CREATE TABLE pharma_cleanroom_grades (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            system TEXT NOT NULL,
            class_label TEXT NOT NULL,
            particle_05_limit INTEGER NOT NULL,
            particle_5_limit INTEGER NOT NULL,
            microbial_limit_cfu INTEGER NOT NULL,
            air_changes_per_hour INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_grades_system
            ON pharma_cleanroom_grades(system, class_label, status);
        CREATE TABLE pharma_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            grade_id INTEGER NOT NULL REFERENCES pharma_cleanroom_grades(id),
            change_frequency TEXT NOT NULL,
            max_wear_minutes INTEGER NOT NULL,
            changes_per_shift INTEGER NOT NULL,
            sterile_required INTEGER NOT NULL DEFAULT 0,
            price_per_set_cents INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_programmes_customer
            ON pharma_programmes(customer_id, status, effective_from);
        CREATE TABLE pharma_programme_garments (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES pharma_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            role TEXT NOT NULL,
            quantity_per_set INTEGER NOT NULL,
            UNIQUE (programme_id, item_id)
        );
        CREATE INDEX idx_pharma_garments_programme
            ON pharma_programme_garments(programme_id, role);
        CREATE TABLE pharma_gowning_qualifications (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            operator_code TEXT NOT NULL,
            programme_id INTEGER NOT NULL REFERENCES pharma_programmes(id),
            grade_id INTEGER NOT NULL REFERENCES pharma_cleanroom_grades(id),
            required_passes INTEGER NOT NULL DEFAULT 3,
            consecutive_passes INTEGER NOT NULL DEFAULT 0,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            qualified_on TEXT NOT NULL DEFAULT '',
            expires_on TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_gowning_operator
            ON pharma_gowning_qualifications(operator_code, status, expires_on);
        CREATE TABLE pharma_gowning_attempts (
            id INTEGER PRIMARY KEY,
            qualification_id INTEGER NOT NULL
                REFERENCES pharma_gowning_qualifications(id),
            attempted_on TEXT NOT NULL,
            result TEXT NOT NULL,
            particle_count INTEGER NOT NULL DEFAULT 0,
            assessor_code TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_attempts_qualification
            ON pharma_gowning_attempts(qualification_id, attempted_on);
        CREATE TABLE pharma_sterilisation_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES pharma_programmes(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            method TEXT NOT NULL,
            quantity_sets INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            total_cents INTEGER NOT NULL,
            min_dose_deci_kgy INTEGER NOT NULL,
            max_dose_deci_kgy INTEGER NOT NULL,
            required_dosimeters INTEGER NOT NULL DEFAULT 3,
            shelf_life_days INTEGER NOT NULL DEFAULT 180,
            planned_on TEXT NOT NULL,
            processed_on TEXT NOT NULL DEFAULT '',
            processed_by TEXT NOT NULL DEFAULT '',
            submitted_on TEXT NOT NULL DEFAULT '',
            submitted_by TEXT NOT NULL DEFAULT '',
            released_on TEXT NOT NULL DEFAULT '',
            released_by TEXT NOT NULL DEFAULT '',
            sterile_expiry_on TEXT NOT NULL DEFAULT '',
            reject_reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_batches_programme
            ON pharma_sterilisation_batches(programme_id, status, planned_on);
        CREATE TABLE pharma_dose_records (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL
                REFERENCES pharma_sterilisation_batches(id),
            dosimeter_code TEXT NOT NULL,
            position TEXT NOT NULL,
            dose_deci_kgy INTEGER NOT NULL,
            recorded_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (batch_id, dosimeter_code)
        );
        CREATE INDEX idx_pharma_dose_batch
            ON pharma_dose_records(batch_id, dose_deci_kgy);
        CREATE TABLE pharma_test_results (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            batch_id INTEGER NOT NULL
                REFERENCES pharma_sterilisation_batches(id),
            test_kind TEXT NOT NULL,
            sample_code TEXT NOT NULL,
            result_value INTEGER NOT NULL,
            limit_value INTEGER NOT NULL,
            alert_bps INTEGER NOT NULL DEFAULT 8000,
            alert INTEGER NOT NULL DEFAULT 0,
            outcome TEXT NOT NULL,
            tested_on TEXT NOT NULL,
            lab_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            invalidated_by TEXT NOT NULL DEFAULT '',
            invalidated_on TEXT NOT NULL DEFAULT '',
            invalidate_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_tests_batch
            ON pharma_test_results(batch_id, test_kind, outcome, status);
        CREATE TABLE pharma_capa_actions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            owner_code TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            completed_on TEXT NOT NULL DEFAULT '',
            completed_by TEXT NOT NULL DEFAULT '',
            verified_on TEXT NOT NULL DEFAULT '',
            verified_by TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_capa_status
            ON pharma_capa_actions(status, due_on);
        CREATE TABLE pharma_oos_investigations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            test_result_id INTEGER NOT NULL REFERENCES pharma_test_results(id),
            batch_id INTEGER NOT NULL
                REFERENCES pharma_sterilisation_batches(id),
            opened_on TEXT NOT NULL,
            opened_by TEXT NOT NULL,
            root_cause TEXT NOT NULL DEFAULT 'unknown',
            disposition TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            closed_on TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            capa_id INTEGER REFERENCES pharma_capa_actions(id),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_oos_batch
            ON pharma_oos_investigations(batch_id, status);
        CREATE TABLE pharma_validation_protocols (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            protocol_kind TEXT NOT NULL,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            programme_id INTEGER REFERENCES pharma_programmes(id),
            equipment_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            approved_on TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_protocols_plant
            ON pharma_validation_protocols(plant_id, protocol_kind, status);
        CREATE TABLE pharma_validation_steps (
            id INTEGER PRIMARY KEY,
            protocol_id INTEGER NOT NULL
                REFERENCES pharma_validation_protocols(id),
            sequence INTEGER NOT NULL,
            description TEXT NOT NULL,
            expected TEXT NOT NULL,
            actual TEXT NOT NULL DEFAULT '',
            result TEXT NOT NULL DEFAULT 'pending',
            executed_by TEXT NOT NULL DEFAULT '',
            executed_on TEXT NOT NULL DEFAULT '',
            UNIQUE (protocol_id, sequence)
        );
        CREATE INDEX idx_pharma_steps_protocol
            ON pharma_validation_steps(protocol_id, sequence);
        CREATE TABLE pharma_deviations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            source_kind TEXT NOT NULL,
            batch_id INTEGER REFERENCES pharma_sterilisation_batches(id),
            protocol_id INTEGER REFERENCES pharma_validation_protocols(id),
            severity TEXT NOT NULL,
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            opened_on TEXT NOT NULL,
            opened_by TEXT NOT NULL,
            closed_on TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            capa_id INTEGER REFERENCES pharma_capa_actions(id),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pharma_deviations_status
            ON pharma_deviations(status, severity, opened_on);
        """,
    ),
)
