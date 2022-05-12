"""Schema migration v15: people, rostering, quality and safety tables.

Kept in its own module at a round boundary, like the earlier split, so no
migration file grows into a god file. The composed tuple in
:mod:`linenloop.migrations` remains the single append-only sequence.
"""

from __future__ import annotations

PEOPLE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        15,
        """
        CREATE TABLE staff (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            employment_kind TEXT NOT NULL DEFAULT 'permanent',
            hourly_rate_cents INTEGER NOT NULL DEFAULT 0,
            weekly_contract_minutes INTEGER NOT NULL DEFAULT 2400,
            annual_leave_days INTEGER NOT NULL DEFAULT 25,
            licence_class TEXT NOT NULL DEFAULT '',
            licence_expires_on TEXT,
            medical_expires_on TEXT,
            started_on TEXT,
            ended_on TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE staff_leave (
            id INTEGER PRIMARY KEY,
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            kind TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            reason TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE training_courses (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            validity_days INTEGER,
            required_roles TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE training_records (
            id INTEGER PRIMARY KEY,
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            course_id INTEGER NOT NULL REFERENCES training_courses(id),
            completed_on TEXT NOT NULL,
            expires_on TEXT,
            assessor TEXT NOT NULL DEFAULT '',
            result TEXT NOT NULL DEFAULT 'pass',
            created_at TEXT NOT NULL
        );
        CREATE TABLE roster_shifts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            staff_id INTEGER NOT NULL REFERENCES staff(id),
            plant_id INTEGER REFERENCES plants(id),
            role TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 0,
            route_id INTEGER REFERENCES routes(id),
            vehicle_id INTEGER REFERENCES vehicles(id),
            status TEXT NOT NULL DEFAULT 'planned',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE defect_codes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'major',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE inspections (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            item_id INTEGER REFERENCES items(id),
            batch_id INTEGER REFERENCES wash_batches(id),
            lot_size INTEGER NOT NULL,
            sample_size INTEGER NOT NULL,
            accept_number INTEGER NOT NULL,
            reject_number INTEGER NOT NULL,
            aql_basis_points INTEGER NOT NULL,
            inspector TEXT NOT NULL DEFAULT '',
            inspected_on TEXT,
            status TEXT NOT NULL DEFAULT 'open',
            decision TEXT NOT NULL DEFAULT '',
            disposition TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE inspection_defects (
            inspection_id INTEGER NOT NULL REFERENCES inspections(id),
            defect_code_id INTEGER NOT NULL REFERENCES defect_codes(id),
            quantity INTEGER NOT NULL,
            PRIMARY KEY (inspection_id, defect_code_id)
        );
        CREATE TABLE incidents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            severity TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            staff_id INTEGER REFERENCES staff(id),
            occurred_at TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'reported',
            reported_by TEXT NOT NULL,
            investigation TEXT NOT NULL DEFAULT '',
            root_cause TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE corrective_actions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            incident_id INTEGER NOT NULL REFERENCES incidents(id),
            description TEXT NOT NULL,
            owner_staff_id INTEGER REFERENCES staff(id),
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            completed_at TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            verified_by TEXT NOT NULL DEFAULT '',
            verified_at TEXT,
            evidence TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_staff_plant_role ON staff(plant_id, role, status);
        CREATE INDEX idx_leave_staff_dates ON staff_leave(staff_id, starts_on, ends_on);
        CREATE INDEX idx_training_staff_course
            ON training_records(staff_id, course_id, completed_on);
        CREATE INDEX idx_roster_staff_time ON roster_shifts(staff_id, starts_at, ends_at);
        CREATE INDEX idx_roster_day ON roster_shifts(starts_at, status);
        CREATE INDEX idx_inspections_status ON inspections(status, inspected_on);
        CREATE INDEX idx_incidents_status ON incidents(status, severity, occurred_at);
        CREATE INDEX idx_actions_due ON corrective_actions(status, due_on);
        """,
    ),
)
