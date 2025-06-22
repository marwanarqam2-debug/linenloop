"""Schema migration v57: smart plant (sensor telemetry and digital twin).

The plant floor already has machines, meters and OEE events; this
round adds the condition-monitoring layer over them. Sensors are
registered against a plant (and usually a machine) with a kind whose
canonical unit and hard physical range are fixed in code, a plausible
operating range the operator may narrow, and a linear calibration
(gain in basis points, offset in milli-units) applied at ingest.

Every measured quantity is an integer count of milli-units
(``value_milli``: 72.5 degrees C is 72500). No float is stored
anywhere in this schema: rollups keep exact integer count/sum/min/max
and derive means by one rounded division, trend slopes are exact
rationals rounded once into milli-units per day, and utilisation is
basis points. Readings snapshot the calibrated value at ingest, so a
later recalibration never rewrites history; the raw value travels
alongside for audit.

Telemetry arrives as files (CSV or JSON) because that is what plant
gateways export. Each import is a coded batch whose counters mirror
its readings and per-row failures exactly, duplicates are recognised
by (sensor, timestamp) and never double-counted, and late
(out-of-order) rows are accepted and flagged rather than refused --
rollups are rebuilt on demand, so late data simply lands.

Predictive maintenance is rule-based and honest about it: threshold,
trend (least-squares over a window, exact rational arithmetic) and
run-hours models produce assessments with a risk band and a
remaining-life estimate, and work orders are generated from them.
The digital twin is a linear flow of stages per plant with links for
transfer time; snapshots freeze bottleneck/utilisation arithmetic and
what-if runs are pure computation over the same model. Nothing here
claims to be a machine-learning model or a live control system: it
records, aggregates and projects, and every projection names its rule.
"""

from __future__ import annotations

SMARTPLANT_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        57,
        """
        CREATE TABLE smartplant_sensors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            machine_id INTEGER REFERENCES machines(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            unit TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            sample_interval_seconds INTEGER NOT NULL DEFAULT 60,
            min_value_milli INTEGER NOT NULL,
            max_value_milli INTEGER NOT NULL,
            calibration_offset_milli INTEGER NOT NULL DEFAULT 0,
            calibration_gain_bps INTEGER NOT NULL DEFAULT 10000,
            calibrated_on TEXT NOT NULL DEFAULT '',
            calibration_due_on TEXT NOT NULL DEFAULT '',
            installed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sp_sensors_plant
            ON smartplant_sensors(plant_id, status);
        CREATE INDEX idx_sp_sensors_machine
            ON smartplant_sensors(machine_id, status);
        CREATE TABLE smartplant_calibrations (
            id INTEGER PRIMARY KEY,
            sensor_id INTEGER NOT NULL REFERENCES smartplant_sensors(id),
            on_date TEXT NOT NULL,
            reference_milli INTEGER NOT NULL,
            observed_milli INTEGER NOT NULL,
            corrected_milli INTEGER NOT NULL,
            drift_milli INTEGER NOT NULL,
            tolerance_milli INTEGER NOT NULL,
            result TEXT NOT NULL,
            offset_before_milli INTEGER NOT NULL,
            offset_after_milli INTEGER NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sp_calibrations_sensor
            ON smartplant_calibrations(sensor_id, on_date);
        CREATE TABLE smartplant_import_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            source_name TEXT NOT NULL,
            format TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'completed',
            rows_total INTEGER NOT NULL DEFAULT 0,
            rows_imported INTEGER NOT NULL DEFAULT 0,
            rows_duplicate INTEGER NOT NULL DEFAULT 0,
            rows_failed INTEGER NOT NULL DEFAULT 0,
            rows_out_of_order INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE smartplant_readings (
            id INTEGER PRIMARY KEY,
            sensor_id INTEGER NOT NULL REFERENCES smartplant_sensors(id),
            batch_id INTEGER REFERENCES smartplant_import_batches(id),
            observed_at TEXT NOT NULL,
            raw_value_milli INTEGER NOT NULL,
            value_milli INTEGER NOT NULL,
            quality TEXT NOT NULL DEFAULT 'good',
            late INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (sensor_id, observed_at)
        );
        CREATE INDEX idx_sp_readings_sensor_time
            ON smartplant_readings(sensor_id, observed_at);
        CREATE INDEX idx_sp_readings_batch
            ON smartplant_readings(batch_id);
        CREATE TABLE smartplant_import_failures (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES smartplant_import_batches(id),
            row_number INTEGER NOT NULL,
            error_code TEXT NOT NULL,
            message TEXT NOT NULL,
            raw_text TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_sp_failures_batch
            ON smartplant_import_failures(batch_id, row_number);
        CREATE TABLE smartplant_rollups (
            id INTEGER PRIMARY KEY,
            sensor_id INTEGER NOT NULL REFERENCES smartplant_sensors(id),
            bucket_kind TEXT NOT NULL,
            bucket_start TEXT NOT NULL,
            sample_count INTEGER NOT NULL,
            sum_milli INTEGER NOT NULL,
            min_milli INTEGER NOT NULL,
            max_milli INTEGER NOT NULL,
            mean_milli INTEGER NOT NULL,
            suspect_count INTEGER NOT NULL DEFAULT 0,
            built_by TEXT NOT NULL,
            built_at TEXT NOT NULL,
            UNIQUE (sensor_id, bucket_kind, bucket_start)
        );
        CREATE INDEX idx_sp_rollups_sensor
            ON smartplant_rollups(sensor_id, bucket_kind, bucket_start);
        CREATE TABLE smartplant_alert_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            sensor_id INTEGER NOT NULL REFERENCES smartplant_sensors(id),
            name TEXT NOT NULL,
            comparator TEXT NOT NULL,
            threshold_milli INTEGER NOT NULL,
            sustain_samples INTEGER NOT NULL DEFAULT 1,
            severity TEXT NOT NULL DEFAULT 'warning',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sp_rules_sensor
            ON smartplant_alert_rules(sensor_id, status);
        CREATE TABLE smartplant_alerts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            rule_id INTEGER NOT NULL REFERENCES smartplant_alert_rules(id),
            sensor_id INTEGER NOT NULL REFERENCES smartplant_sensors(id),
            triggered_at TEXT NOT NULL,
            value_milli INTEGER NOT NULL,
            threshold_milli INTEGER NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            acknowledged_by TEXT NOT NULL DEFAULT '',
            acknowledged_at TEXT NOT NULL DEFAULT '',
            resolved_by TEXT NOT NULL DEFAULT '',
            resolved_at TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (rule_id, triggered_at)
        );
        CREATE INDEX idx_sp_alerts_status
            ON smartplant_alerts(status, severity);
        CREATE TABLE smartplant_maintenance_models (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            sensor_id INTEGER REFERENCES smartplant_sensors(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            direction TEXT NOT NULL DEFAULT 'above',
            threshold_milli INTEGER NOT NULL DEFAULT 0,
            window_samples INTEGER NOT NULL DEFAULT 0,
            rated_life_hours INTEGER NOT NULL DEFAULT 0,
            service_interval_hours INTEGER NOT NULL DEFAULT 0,
            warn_remaining_hours INTEGER NOT NULL DEFAULT 0,
            last_service_value_milli INTEGER NOT NULL DEFAULT 0,
            estimated_cost_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sp_models_machine
            ON smartplant_maintenance_models(machine_id, status);
        CREATE TABLE smartplant_assessments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            model_id INTEGER NOT NULL
                REFERENCES smartplant_maintenance_models(id),
            assessed_at TEXT NOT NULL,
            current_value_milli INTEGER NOT NULL,
            slope_milli_per_day INTEGER NOT NULL DEFAULT 0,
            sample_count INTEGER NOT NULL DEFAULT 0,
            risk_band TEXT NOT NULL,
            remaining_hours INTEGER,
            predicted_crossing_at TEXT NOT NULL DEFAULT '',
            recommendation TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sp_assessments_model
            ON smartplant_assessments(model_id, assessed_at);
        CREATE TABLE smartplant_work_orders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            model_id INTEGER REFERENCES smartplant_maintenance_models(id),
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            title TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'normal',
            status TEXT NOT NULL DEFAULT 'open',
            due_on TEXT NOT NULL DEFAULT '',
            estimated_cost_cents INTEGER NOT NULL DEFAULT 0,
            actual_cost_cents INTEGER NOT NULL DEFAULT 0,
            generated_from TEXT NOT NULL DEFAULT 'manual',
            source_ref TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            completed_by TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_sp_work_orders_machine
            ON smartplant_work_orders(machine_id, status);
        CREATE INDEX idx_sp_work_orders_model
            ON smartplant_work_orders(model_id, status);
        CREATE TABLE smartplant_twin_nodes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL,
            stage TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            rate_pieces_per_hour INTEGER NOT NULL,
            machines_count INTEGER NOT NULL DEFAULT 1,
            buffer_pieces INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (plant_id, sequence)
        );
        CREATE INDEX idx_sp_twin_nodes_plant
            ON smartplant_twin_nodes(plant_id, sequence);
        CREATE TABLE smartplant_twin_links (
            id INTEGER PRIMARY KEY,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            from_node_id INTEGER NOT NULL REFERENCES smartplant_twin_nodes(id),
            to_node_id INTEGER NOT NULL REFERENCES smartplant_twin_nodes(id),
            transfer_minutes INTEGER NOT NULL DEFAULT 0,
            share_bps INTEGER NOT NULL DEFAULT 10000,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (from_node_id, to_node_id)
        );
        CREATE TABLE smartplant_twin_snapshots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            taken_at TEXT NOT NULL,
            demand_pieces_per_hour INTEGER NOT NULL,
            bottleneck_node_code TEXT NOT NULL DEFAULT '',
            effective_capacity_pph INTEGER NOT NULL DEFAULT 0,
            throughput_pph INTEGER NOT NULL DEFAULT 0,
            shortfall_pph INTEGER NOT NULL DEFAULT 0,
            utilisation_bps INTEGER NOT NULL DEFAULT 0,
            wip_pieces INTEGER NOT NULL DEFAULT 0,
            lead_time_minutes INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE smartplant_twin_snapshot_lines (
            id INTEGER PRIMARY KEY,
            snapshot_id INTEGER NOT NULL
                REFERENCES smartplant_twin_snapshots(id),
            node_id INTEGER NOT NULL REFERENCES smartplant_twin_nodes(id),
            capacity_pph INTEGER NOT NULL,
            utilisation_bps INTEGER NOT NULL,
            queue_pieces INTEGER NOT NULL DEFAULT 0,
            wait_minutes INTEGER NOT NULL DEFAULT 0,
            UNIQUE (snapshot_id, node_id)
        );
        """,
    ),
)
