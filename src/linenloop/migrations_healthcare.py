"""Schema migration v40: healthcare vertical tables.

Ward protocols, compliance evidence, sterile packs and cycles,
theatre cases, outbreaks and stock quarantine, all referencing
existing customers, sites, items, deliveries, wash batches and
incidents. Money is integer cents; temperatures are tenths."""

from __future__ import annotations

HEALTHCARE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        40,
        """
        CREATE TABLE ward_protocols (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            ward_type TEXT NOT NULL, name TEXT NOT NULL,
            required_program TEXT NOT NULL, bed_count INTEGER NOT NULL,
            change_frequency_hours INTEGER NOT NULL,
            max_turnaround_hours INTEGER NOT NULL,
            barrier_required INTEGER NOT NULL DEFAULT 0,
            sterile_required INTEGER NOT NULL DEFAULT 0,
            enhanced INTEGER NOT NULL DEFAULT 0,
            surcharge_cents_per_kg INTEGER NOT NULL DEFAULT 0,
            audit_interval_days INTEGER NOT NULL,
            effective_from TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL,
            activated_at TEXT, retired_at TEXT
        );
        CREATE INDEX idx_ward_protocols_scope
            ON ward_protocols(customer_id, site_id, ward_type, enhanced, status);
        CREATE TABLE protocol_requirements (
            protocol_id INTEGER NOT NULL REFERENCES ward_protocols(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity_per_day INTEGER NOT NULL, min_stock INTEGER NOT NULL,
            sterile_item INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (protocol_id, item_id)
        );
        CREATE TABLE compliance_checks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            protocol_id INTEGER NOT NULL REFERENCES ward_protocols(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            wash_batch_id INTEGER REFERENCES wash_batches(id),
            outbreak_id INTEGER REFERENCES outbreaks(id),
            checked_at TEXT NOT NULL, checked_by TEXT NOT NULL,
            result TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
            score_bps INTEGER NOT NULL,
            checked_quantity INTEGER NOT NULL DEFAULT 0,
            noncompliant_quantity INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            closed_at TEXT
        );
        CREATE INDEX idx_compliance_protocol
            ON compliance_checks(protocol_id, checked_at);
        CREATE INDEX idx_compliance_outbreak
            ON compliance_checks(outbreak_id, result, checked_at);
        CREATE TABLE compliance_findings (
            id INTEGER PRIMARY KEY,
            check_id INTEGER NOT NULL REFERENCES compliance_checks(id),
            rule TEXT NOT NULL, severity TEXT NOT NULL,
            item_id INTEGER REFERENCES items(id),
            expected TEXT NOT NULL DEFAULT '', observed TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            resolved_by TEXT NOT NULL DEFAULT '', resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            UNIQUE (check_id, rule, item_id)
        );
        CREATE INDEX idx_findings_check ON compliance_findings(check_id, status);
        CREATE TABLE sterile_pack_types (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
            method TEXT NOT NULL, shelf_life_days INTEGER NOT NULL,
            price_cents INTEGER NOT NULL,
            storage_min_c_x10 INTEGER NOT NULL, storage_max_c_x10 INTEGER NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE pack_type_lines (
            pack_type_id INTEGER NOT NULL REFERENCES sterile_pack_types(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            PRIMARY KEY (pack_type_id, item_id)
        );
        CREATE TABLE sterile_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            pack_type_id INTEGER NOT NULL REFERENCES sterile_pack_types(id),
            status TEXT NOT NULL DEFAULT 'assembled',
            assembled_on TEXT NOT NULL,
            wash_batch_id INTEGER REFERENCES wash_batches(id),
            sterilised_at TEXT, expires_on TEXT,
            last_cycle_id INTEGER REFERENCES sterilisation_cycles(id),
            cycle_count INTEGER NOT NULL DEFAULT 0,
            last_cycle_cost_cents INTEGER NOT NULL DEFAULT 0,
            holder_customer_id INTEGER REFERENCES customers(id),
            holder_site_id INTEGER REFERENCES customer_sites(id),
            issued_at TEXT, opened_at TEXT,
            quarantine_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sterile_packs_status
            ON sterile_packs(pack_type_id, status, expires_on);
        CREATE INDEX idx_sterile_packs_holder
            ON sterile_packs(holder_customer_id, holder_site_id, status);
        CREATE TABLE sterilisation_cycles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE, method TEXT NOT NULL,
            steriliser_label TEXT NOT NULL, capacity_packs INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'running',
            started_at TEXT NOT NULL, finished_at TEXT,
            temperature_c_x10 INTEGER, pressure_kpa INTEGER,
            duration_minutes INTEGER, indicator_result TEXT,
            cost_cents INTEGER NOT NULL DEFAULT 0,
            operator TEXT NOT NULL, failure_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_cycles_status ON sterilisation_cycles(status, started_at);
        CREATE TABLE cycle_packs (
            cycle_id INTEGER NOT NULL REFERENCES sterilisation_cycles(id),
            pack_id INTEGER NOT NULL REFERENCES sterile_packs(id),
            result TEXT NOT NULL DEFAULT 'pending',
            allocated_cents INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (cycle_id, pack_id)
        );
        CREATE TABLE pack_events (
            id INTEGER PRIMARY KEY,
            pack_id INTEGER NOT NULL REFERENCES sterile_packs(id),
            event TEXT NOT NULL, from_status TEXT NOT NULL,
            to_status TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '', actor TEXT NOT NULL,
            occurred_at TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pack_events_pack ON pack_events(pack_id, id);
        CREATE TABLE pack_recalls (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE, reason TEXT NOT NULL,
            severity TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
            cycle_id INTEGER REFERENCES sterilisation_cycles(id),
            pack_type_id INTEGER REFERENCES sterile_pack_types(id),
            customer_id INTEGER REFERENCES customers(id),
            sterilised_from TEXT, sterilised_to TEXT,
            initiated_by TEXT NOT NULL, initiated_at TEXT NOT NULL,
            contained_at TEXT, closed_by TEXT NOT NULL DEFAULT '',
            closed_at TEXT, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pack_recalls_status ON pack_recalls(status, initiated_at);
        CREATE TABLE recall_lines (
            recall_id INTEGER NOT NULL REFERENCES pack_recalls(id),
            pack_id INTEGER NOT NULL REFERENCES sterile_packs(id),
            disposition TEXT NOT NULL DEFAULT 'pending',
            disposition_note TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '', decided_at TEXT,
            pack_value_cents INTEGER NOT NULL,
            PRIMARY KEY (recall_id, pack_id)
        );
        CREATE TABLE procedure_types (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
            specialty TEXT NOT NULL, duration_minutes INTEGER NOT NULL,
            turnover_minutes INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE procedure_pack_lines (
            procedure_id INTEGER NOT NULL REFERENCES procedure_types(id),
            pack_type_id INTEGER NOT NULL REFERENCES sterile_pack_types(id),
            quantity INTEGER NOT NULL, mandatory INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (procedure_id, pack_type_id)
        );
        CREATE TABLE theatre_cases (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            procedure_id INTEGER NOT NULL REFERENCES procedure_types(id),
            scheduled_at TEXT NOT NULL, theatre_label TEXT NOT NULL,
            case_ref TEXT NOT NULL, urgency TEXT NOT NULL DEFAULT 'elective',
            estimated_minutes INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            started_at TEXT, completed_at TEXT,
            actual_minutes INTEGER, consumed_cents INTEGER NOT NULL DEFAULT 0,
            waste_cents INTEGER NOT NULL DEFAULT 0,
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_theatre_cases_slot
            ON theatre_cases(customer_id, site_id, theatre_label, scheduled_at);
        CREATE INDEX idx_theatre_cases_status
            ON theatre_cases(status, scheduled_at);
        CREATE TABLE case_pack_allocations (
            case_id INTEGER NOT NULL REFERENCES theatre_cases(id),
            pack_id INTEGER NOT NULL REFERENCES sterile_packs(id),
            status TEXT NOT NULL DEFAULT 'reserved',
            allocated_at TEXT NOT NULL, opened_at TEXT, closed_at TEXT,
            pack_value_cents INTEGER NOT NULL,
            PRIMARY KEY (case_id, pack_id)
        );
        CREATE INDEX idx_case_allocations_pack
            ON case_pack_allocations(pack_id, status);
        CREATE TABLE outbreaks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            ward_type TEXT NOT NULL, pathogen_kind TEXT NOT NULL,
            organism TEXT NOT NULL DEFAULT '', severity TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'declared',
            declared_by TEXT NOT NULL, declared_at TEXT NOT NULL,
            incident_id INTEGER REFERENCES incidents(id),
            enhanced_protocol_id INTEGER REFERENCES ward_protocols(id),
            enhanced_activated_at TEXT, enhanced_deactivated_at TEXT,
            min_clearance_days INTEGER NOT NULL,
            required_clearance_checks INTEGER NOT NULL,
            contained_at TEXT, cleared_at TEXT, closed_at TEXT,
            clearance_note TEXT NOT NULL DEFAULT '',
            close_summary TEXT NOT NULL DEFAULT '',
            response_cost_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_outbreaks_scope
            ON outbreaks(customer_id, site_id, ward_type, status);
        CREATE TABLE outbreak_actions (
            id INTEGER PRIMARY KEY,
            outbreak_id INTEGER NOT NULL REFERENCES outbreaks(id),
            kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            due_at TEXT NOT NULL, done_at TEXT,
            done_by TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (outbreak_id, kind)
        );
        CREATE INDEX idx_outbreak_actions_due
            ON outbreak_actions(status, due_at);
        CREATE TABLE stock_quarantines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            item_id INTEGER NOT NULL REFERENCES items(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            outbreak_id INTEGER REFERENCES outbreaks(id),
            source_location TEXT NOT NULL, quantity INTEGER NOT NULL,
            unit_value_cents INTEGER NOT NULL, total_value_cents INTEGER NOT NULL,
            reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'quarantined',
            quarantined_by TEXT NOT NULL, quarantined_at TEXT NOT NULL,
            disposition TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '', decided_at TEXT,
            decision_note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE INDEX idx_stock_quarantines_status
            ON stock_quarantines(status, customer_id, outbreak_id);
        """,
    ),
)
