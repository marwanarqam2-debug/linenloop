"""Schema migration v68: automotive & manufacturing workwear.

Earlier rounds dressed hotel, healthcare and cleanroom staff; a
vehicle plant is a different problem. Paint-shop garments must be
lint-free to a contamination class or they ruin a finish, ESD
garments for electronics lines must hold a measured resistance
window or they protect nothing, and every coverall is issued to a
coded worker on a named line and shift so the plant can be charged
exactly where the work happens. This round adds that layer:
plants, lines and shifts; workwear programmes per role with their
garment items; coded workers, lockers and changeovers; individual
garments with wash-life tracking; issue/return/lost records;
paint-shop wash batches validated against particle ceilings; ESD
resistance tests in exact integer ohms; repair-or-replace
decisions against a stated threshold; charge runs apportioned by
line and shift to the cent; and compliance audits.

Money is integer USD cents, ratios basis points, resistance
integer ohms and particle counts integers; no float is ever
stored. Workers are coded references only, so the round holds no
personal data.
"""

from __future__ import annotations

FACTORY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        68,
        """
        CREATE TABLE factory_plants (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            plant_kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_plants_status ON factory_plants(status, plant_kind);
        CREATE TABLE factory_lines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            name TEXT NOT NULL,
            line_kind TEXT NOT NULL,
            zone_class TEXT NOT NULL DEFAULT 'none',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_lines_plant ON factory_lines(plant_id, status, line_kind);
        CREATE TABLE factory_shifts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            name TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            headcount INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_shifts_plant ON factory_shifts(plant_id, status);
        CREATE TABLE factory_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            name TEXT NOT NULL,
            role_code TEXT NOT NULL,
            garment_kind TEXT NOT NULL,
            sets_per_worker INTEGER NOT NULL DEFAULT 1,
            changes_per_week INTEGER NOT NULL DEFAULT 1,
            weekly_rate_cents INTEGER NOT NULL DEFAULT 0,
            paint_class TEXT NOT NULL DEFAULT 'none',
            requires_esd INTEGER NOT NULL DEFAULT 0,
            esd_min_ohms INTEGER NOT NULL DEFAULT 0,
            esd_max_ohms INTEGER NOT NULL DEFAULT 0,
            esd_interval_days INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_programmes_plant
            ON factory_programmes(plant_id, role_code, status);
        CREATE TABLE factory_programme_items (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES factory_programmes(id),
            item_kind TEXT NOT NULL,
            qty_per_set INTEGER NOT NULL DEFAULT 1,
            unit_rate_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (programme_id, item_kind)
        );
        CREATE INDEX idx_factory_programme_items_prog
            ON factory_programme_items(programme_id, item_kind);
        CREATE TABLE factory_workers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            line_id INTEGER REFERENCES factory_lines(id),
            shift_id INTEGER REFERENCES factory_shifts(id),
            role_code TEXT NOT NULL,
            size_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_workers_plant
            ON factory_workers(plant_id, role_code, status);
        CREATE INDEX idx_factory_workers_line ON factory_workers(line_id, shift_id, status);
        CREATE TABLE factory_lockers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            zone TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 1,
            assigned_worker_id INTEGER REFERENCES factory_workers(id),
            status TEXT NOT NULL DEFAULT 'available',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_lockers_plant ON factory_lockers(plant_id, status, zone);
        CREATE TABLE factory_changeovers (
            id INTEGER PRIMARY KEY,
            locker_id INTEGER NOT NULL REFERENCES factory_lockers(id),
            worker_id INTEGER NOT NULL REFERENCES factory_workers(id),
            kind TEXT NOT NULL,
            changed_on TEXT NOT NULL,
            garment_count INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_changeovers_locker
            ON factory_changeovers(locker_id, changed_on);
        CREATE TABLE factory_garments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES factory_programmes(id),
            garment_kind TEXT NOT NULL,
            size_code TEXT NOT NULL,
            contamination_class TEXT NOT NULL DEFAULT 'none',
            esd_rated INTEGER NOT NULL DEFAULT 0,
            wash_count INTEGER NOT NULL DEFAULT 0,
            max_washes INTEGER NOT NULL DEFAULT 50,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'in_stock',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_garments_prog ON factory_garments(programme_id, status);
        CREATE TABLE factory_issues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            worker_id INTEGER NOT NULL REFERENCES factory_workers(id),
            garment_id INTEGER NOT NULL REFERENCES factory_garments(id),
            issued_on TEXT NOT NULL,
            due_back_on TEXT NOT NULL,
            returned_on TEXT NOT NULL DEFAULT '',
            condition_out TEXT NOT NULL DEFAULT 'good',
            condition_in TEXT NOT NULL DEFAULT '',
            charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'issued',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_issues_worker ON factory_issues(worker_id, status, due_back_on);
        CREATE INDEX idx_factory_issues_garment ON factory_issues(garment_id, status);
        CREATE TABLE factory_paint_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            line_id INTEGER NOT NULL REFERENCES factory_lines(id),
            contamination_class TEXT NOT NULL,
            garment_count INTEGER NOT NULL DEFAULT 0,
            particle_limit INTEGER NOT NULL DEFAULT 0,
            reading_count INTEGER NOT NULL DEFAULT 0,
            sum_particles INTEGER NOT NULL DEFAULT 0,
            max_particles INTEGER NOT NULL DEFAULT 0,
            wash_temp_c INTEGER NOT NULL DEFAULT 0,
            verdict TEXT NOT NULL DEFAULT '',
            washed_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            validated_by TEXT NOT NULL DEFAULT '',
            validated_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_paint_plant
            ON factory_paint_batches(plant_id, status, washed_on);
        CREATE TABLE factory_paint_readings (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES factory_paint_batches(id),
            position INTEGER NOT NULL,
            particles INTEGER NOT NULL,
            UNIQUE (batch_id, position)
        );
        CREATE INDEX idx_factory_paint_readings_batch
            ON factory_paint_readings(batch_id, position);
        CREATE TABLE factory_esd_tests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            garment_id INTEGER NOT NULL REFERENCES factory_garments(id),
            tested_on TEXT NOT NULL,
            resistance_ohms INTEGER NOT NULL,
            min_ohms INTEGER NOT NULL,
            max_ohms INTEGER NOT NULL,
            verdict TEXT NOT NULL DEFAULT '',
            next_due_on TEXT NOT NULL DEFAULT '',
            tester TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_esd_garment ON factory_esd_tests(garment_id, tested_on);
        CREATE TABLE factory_repairs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            garment_id INTEGER NOT NULL REFERENCES factory_garments(id),
            fault_kind TEXT NOT NULL,
            opened_on TEXT NOT NULL,
            repair_cents INTEGER NOT NULL DEFAULT 0,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            threshold_bps INTEGER NOT NULL DEFAULT 6000,
            decision TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_repairs_garment ON factory_repairs(garment_id, status);
        CREATE TABLE factory_charge_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            weeks INTEGER NOT NULL DEFAULT 1,
            worker_count INTEGER NOT NULL DEFAULT 0,
            direct_cents INTEGER NOT NULL DEFAULT 0,
            pool_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (plant_id, period_start, period_end)
        );
        CREATE INDEX idx_factory_charge_runs_plant
            ON factory_charge_runs(plant_id, period_end, status);
        CREATE TABLE factory_charge_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES factory_charge_runs(id),
            line_id INTEGER REFERENCES factory_lines(id),
            shift_id INTEGER REFERENCES factory_shifts(id),
            worker_count INTEGER NOT NULL DEFAULT 0,
            direct_cents INTEGER NOT NULL DEFAULT 0,
            shared_cents INTEGER NOT NULL DEFAULT 0,
            amount_cents INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_factory_charge_lines_run ON factory_charge_lines(run_id, line_id);
        CREATE TABLE factory_audits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES factory_plants(id),
            audit_kind TEXT NOT NULL,
            auditor TEXT NOT NULL,
            audited_on TEXT NOT NULL,
            score_bps INTEGER NOT NULL DEFAULT 0,
            grade TEXT NOT NULL DEFAULT '',
            critical_count INTEGER NOT NULL DEFAULT 0,
            major_count INTEGER NOT NULL DEFAULT 0,
            minor_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'planned',
            corrective_action TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_factory_audits_plant ON factory_audits(plant_id, status, audited_on);
        CREATE TABLE factory_audit_sections (
            id INTEGER PRIMARY KEY,
            audit_id INTEGER NOT NULL REFERENCES factory_audits(id),
            section TEXT NOT NULL,
            earned_points INTEGER NOT NULL,
            possible_points INTEGER NOT NULL,
            UNIQUE (audit_id, section)
        );
        CREATE INDEX idx_factory_audit_sections_audit
            ON factory_audit_sections(audit_id, section);
        """,
    ),
)
