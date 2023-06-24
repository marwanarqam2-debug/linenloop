"""Schema migration v31: production engineering.

Tunnel washers/compartments/runs, changeover rules and sequence
plans, labour operations/time studies/standard history, line-balance
studies/tasks/assignments, and the OEE loss tree/events/runs.
Integers throughout: seconds/minutes, milli-minutes, grams, basis
points, cents. ``changeover_rules.plant_id = 0`` is the all-plants
default, the sentinel pattern ``stock_balances`` uses.
"""

from __future__ import annotations

PRODUCTION_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        31,
        """
        CREATE TABLE tunnel_washers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            machine_id INTEGER NOT NULL UNIQUE REFERENCES machines(id),
            name TEXT NOT NULL,
            transfer_seconds INTEGER NOT NULL,
            batch_capacity_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE tunnel_compartments (
            id INTEGER PRIMARY KEY,
            tunnel_id INTEGER NOT NULL REFERENCES tunnel_washers(id),
            position INTEGER NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'mainwash',
            min_dwell_seconds INTEGER NOT NULL DEFAULT 0,
            capacity_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            UNIQUE (tunnel_id, position)
        );
        CREATE INDEX idx_tunnel_compartments_tunnel
            ON tunnel_compartments(tunnel_id, position);
        CREATE TABLE tunnel_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            tunnel_id INTEGER NOT NULL REFERENCES tunnel_washers(id),
            program TEXT NOT NULL,
            batch_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX idx_tunnel_runs_tunnel ON tunnel_runs(tunnel_id, status);
        CREATE TABLE tunnel_run_batches (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES tunnel_runs(id),
            sequence INTEGER NOT NULL,
            batch_code TEXT NOT NULL DEFAULT '',
            compartment_position INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'queued',
            transfers INTEGER NOT NULL DEFAULT 0,
            entered_at TEXT,
            exited_at TEXT,
            UNIQUE (run_id, sequence)
        );
        CREATE TABLE changeover_rules (
            id INTEGER PRIMARY KEY,
            plant_id INTEGER NOT NULL DEFAULT 0,
            from_program TEXT NOT NULL,
            to_program TEXT NOT NULL,
            from_soil TEXT NOT NULL,
            to_soil TEXT NOT NULL,
            setup_minutes INTEGER NOT NULL,
            rinse_required INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (plant_id, from_program, to_program, from_soil, to_soil)
        );
        CREATE TABLE sequence_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            machine_id INTEGER REFERENCES machines(id),
            status TEXT NOT NULL DEFAULT 'draft',
            method TEXT NOT NULL DEFAULT 'optimised',
            start_program TEXT NOT NULL DEFAULT '',
            start_soil TEXT NOT NULL DEFAULT '',
            tardiness_weight INTEGER NOT NULL DEFAULT 1,
            job_count INTEGER NOT NULL DEFAULT 0,
            fifo_makespan_minutes INTEGER NOT NULL DEFAULT 0,
            fifo_changeover_minutes INTEGER NOT NULL DEFAULT 0,
            fifo_objective_minutes INTEGER NOT NULL DEFAULT 0,
            makespan_minutes INTEGER NOT NULL DEFAULT 0,
            changeover_minutes INTEGER NOT NULL DEFAULT 0,
            processing_minutes INTEGER NOT NULL DEFAULT 0,
            idle_minutes INTEGER NOT NULL DEFAULT 0,
            tardiness_minutes INTEGER NOT NULL DEFAULT 0,
            late_jobs INTEGER NOT NULL DEFAULT 0,
            objective_minutes INTEGER NOT NULL DEFAULT 0,
            saving_minutes INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE sequence_plan_lines (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES sequence_plans(id),
            position INTEGER NOT NULL,
            batch_code TEXT NOT NULL,
            program TEXT NOT NULL,
            soil_class TEXT NOT NULL,
            processing_minutes INTEGER NOT NULL,
            setup_minutes INTEGER NOT NULL DEFAULT 0,
            start_offset_minutes INTEGER NOT NULL DEFAULT 0,
            finish_offset_minutes INTEGER NOT NULL DEFAULT 0,
            due_offset_minutes INTEGER,
            tardiness_minutes INTEGER NOT NULL DEFAULT 0,
            UNIQUE (plan_id, position),
            UNIQUE (plan_id, batch_code)
        );
        CREATE TABLE labour_operations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'piece',
            standard_milli_minutes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE time_studies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            operation_id INTEGER NOT NULL REFERENCES labour_operations(id),
            staff_id INTEGER REFERENCES staff(id),
            studied_on TEXT NOT NULL,
            rating_bps INTEGER NOT NULL DEFAULT 10000,
            allowance_bps INTEGER NOT NULL DEFAULT 1200,
            outlier_method TEXT NOT NULL DEFAULT 'iqr',
            status TEXT NOT NULL DEFAULT 'draft',
            observed_mean_milli_minutes INTEGER NOT NULL DEFAULT 0,
            normal_milli_minutes INTEGER NOT NULL DEFAULT 0,
            standard_milli_minutes INTEGER NOT NULL DEFAULT 0,
            included_count INTEGER NOT NULL DEFAULT 0,
            excluded_count INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finalised_at TEXT
        );
        CREATE INDEX idx_time_studies_operation ON time_studies(operation_id, status);
        CREATE TABLE time_study_observations (
            id INTEGER PRIMARY KEY,
            study_id INTEGER NOT NULL REFERENCES time_studies(id),
            sequence INTEGER NOT NULL,
            observed_milli_minutes INTEGER NOT NULL,
            rating_bps INTEGER,
            excluded INTEGER NOT NULL DEFAULT 0,
            exclude_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (study_id, sequence)
        );
        CREATE TABLE labour_standard_history (
            id INTEGER PRIMARY KEY,
            operation_id INTEGER NOT NULL REFERENCES labour_operations(id),
            study_id INTEGER REFERENCES time_studies(id),
            old_milli_minutes INTEGER NOT NULL DEFAULT 0,
            new_milli_minutes INTEGER NOT NULL,
            actor TEXT NOT NULL,
            changed_at TEXT NOT NULL
        );
        CREATE TABLE line_balance_studies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            available_minutes INTEGER NOT NULL,
            demand_units INTEGER NOT NULL,
            takt_milli_minutes INTEGER NOT NULL DEFAULT 0,
            stations_used INTEGER NOT NULL DEFAULT 0,
            theoretical_stations INTEGER NOT NULL DEFAULT 0,
            balance_efficiency_bps INTEGER NOT NULL DEFAULT 0,
            idle_milli_minutes INTEGER NOT NULL DEFAULT 0,
            bottleneck_station INTEGER NOT NULL DEFAULT 0,
            method TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            balanced_at TEXT
        );
        CREATE TABLE line_tasks (
            id INTEGER PRIMARY KEY,
            study_id INTEGER NOT NULL REFERENCES line_balance_studies(id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            standard_milli_minutes INTEGER NOT NULL,
            predecessors TEXT NOT NULL DEFAULT '',
            operation_code TEXT NOT NULL DEFAULT '',
            UNIQUE (study_id, code)
        );
        CREATE TABLE line_assignments (
            id INTEGER PRIMARY KEY,
            study_id INTEGER NOT NULL REFERENCES line_balance_studies(id),
            task_code TEXT NOT NULL,
            station_number INTEGER NOT NULL,
            position INTEGER NOT NULL,
            UNIQUE (study_id, task_code)
        );
        CREATE INDEX idx_line_assignments_study
            ON line_assignments(study_id, station_number, position);
        CREATE TABLE oee_loss_categories (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            parent_code TEXT REFERENCES oee_loss_categories(code),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            is_planned INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE oee_events (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            category_code TEXT NOT NULL REFERENCES oee_loss_categories(code),
            started_at TEXT NOT NULL,
            ended_at TEXT,
            minutes INTEGER,
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_oee_events_machine ON oee_events(machine_id, started_at);
        CREATE INDEX idx_oee_events_category ON oee_events(category_code, started_at);
        CREATE TABLE oee_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            planned_minutes INTEGER,
            ideal_cycle_milli_minutes INTEGER NOT NULL,
            total_pieces INTEGER NOT NULL DEFAULT 0,
            good_pieces INTEGER NOT NULL DEFAULT 0,
            rewash_pieces INTEGER NOT NULL DEFAULT 0,
            reject_pieces INTEGER NOT NULL DEFAULT 0,
            availability_bps INTEGER NOT NULL DEFAULT 0,
            performance_bps INTEGER NOT NULL DEFAULT 0,
            quality_bps INTEGER NOT NULL DEFAULT 0,
            oee_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finalised_at TEXT
        );
        CREATE INDEX idx_oee_runs_machine ON oee_runs(machine_id, period_start);
        """,
    ),
)
