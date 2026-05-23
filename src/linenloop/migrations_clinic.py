"""Schema migration v72: healthcare II -- clinic, ambulance, care at home.

The hospital round ledgered wards and theatres; this round adds the
smaller, faster cycles around it. A clinic site is a dental or
veterinary practice, an ambulance station or a care-at-home agency;
units are its chairs, surgeries, vehicles, carer rounds and client
homes (synthetic references only). Programmes price the linen each
site cycles -- chair linen, sterile packs, uniforms, vehicle stock,
hospital blanket exchange, home packs -- and par lines state what
each unit should hold. The exchange ledger records every delivery,
collection and flagged return with its lines, so outstanding stock
reconciles exactly per programme, unit and item; infection-flagged
returns open a quarantine case with a decontamination deadline.
Sterile packs carry a shelf-life expiry, wearers a uniform cycle,
visits link a care call to the exchange that serviced it, charge
runs bill reconciled exchanges in integer cents with exact
apportionment, and compliance checks ledger expiry, decon, par and
uniform findings. No REAL column exists anywhere in the round.
"""

from __future__ import annotations

CLINIC_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        72,
        """
        CREATE TABLE clinic_sites (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            site_kind TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            chairs INTEGER NOT NULL DEFAULT 0,
            vehicles INTEGER NOT NULL DEFAULT 0,
            carers INTEGER NOT NULL DEFAULT 0,
            decon_sla_hours INTEGER NOT NULL DEFAULT 24,
            sterile_shelf_days INTEGER NOT NULL DEFAULT 30,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_sites_status ON clinic_sites(status, site_kind);
        CREATE TABLE clinic_units (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES clinic_sites(id),
            unit_kind TEXT NOT NULL,
            ref_code TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (site_id, ref_code)
        );
        CREATE INDEX idx_clinic_units_site ON clinic_units(site_id, status, unit_kind);
        CREATE TABLE clinic_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES clinic_sites(id),
            programme_kind TEXT NOT NULL,
            name TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL DEFAULT '',
            per_piece_cents INTEGER NOT NULL,
            exchange_fee_cents INTEGER NOT NULL DEFAULT 0,
            decon_fee_cents INTEGER NOT NULL DEFAULT 0,
            minimum_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_programmes_site
            ON clinic_programmes(site_id, status, programme_kind);
        CREATE TABLE clinic_par_lines (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            unit_id INTEGER NOT NULL REFERENCES clinic_units(id),
            item_kind TEXT NOT NULL,
            par_qty INTEGER NOT NULL,
            min_qty INTEGER NOT NULL DEFAULT 0,
            UNIQUE (programme_id, unit_id, item_kind)
        );
        CREATE INDEX idx_clinic_par_programme ON clinic_par_lines(programme_id, unit_id);
        CREATE TABLE clinic_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            unit_id INTEGER REFERENCES clinic_units(id),
            pack_kind TEXT NOT NULL,
            sterilised_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'sterile',
            issued_on TEXT NOT NULL DEFAULT '',
            reference_code TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_packs_programme ON clinic_packs(programme_id, status, expires_on);
        CREATE TABLE clinic_charge_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES clinic_sites(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            exchange_count INTEGER NOT NULL DEFAULT 0,
            piece_qty INTEGER NOT NULL DEFAULT 0,
            flagged_qty INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            surcharge_bps INTEGER NOT NULL DEFAULT 0,
            surcharge_cents INTEGER NOT NULL DEFAULT 0,
            tax_bps INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            settled_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            settlement_ref TEXT NOT NULL DEFAULT '',
            void_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_charge_runs_site ON clinic_charge_runs(site_id, status);
        CREATE TABLE clinic_exchanges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            unit_id INTEGER NOT NULL REFERENCES clinic_units(id),
            exchange_kind TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            reference_code TEXT NOT NULL DEFAULT '',
            delivered_qty INTEGER NOT NULL DEFAULT 0,
            collected_qty INTEGER NOT NULL DEFAULT 0,
            flagged_qty INTEGER NOT NULL DEFAULT 0,
            variance_qty INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recorded',
            charge_run_id INTEGER REFERENCES clinic_charge_runs(id),
            reconciled_by TEXT NOT NULL DEFAULT '',
            reconciled_on TEXT NOT NULL DEFAULT '',
            dispute_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_exchanges_programme
            ON clinic_exchanges(programme_id, status, occurred_at);
        CREATE INDEX idx_clinic_exchanges_unit ON clinic_exchanges(unit_id, status);
        CREATE TABLE clinic_exchange_lines (
            id INTEGER PRIMARY KEY,
            exchange_id INTEGER NOT NULL REFERENCES clinic_exchanges(id),
            item_kind TEXT NOT NULL,
            delivered_qty INTEGER NOT NULL DEFAULT 0,
            collected_qty INTEGER NOT NULL DEFAULT 0,
            flagged_qty INTEGER NOT NULL DEFAULT 0,
            UNIQUE (exchange_id, item_kind)
        );
        CREATE INDEX idx_clinic_exchange_lines_exchange
            ON clinic_exchange_lines(exchange_id, item_kind);
        CREATE TABLE clinic_quarantines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            exchange_id INTEGER NOT NULL REFERENCES clinic_exchanges(id),
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            qty INTEGER NOT NULL,
            reason TEXT NOT NULL DEFAULT 'infection_flagged',
            status TEXT NOT NULL DEFAULT 'quarantined',
            flagged_at TEXT NOT NULL,
            due_at TEXT NOT NULL,
            decon_started_at TEXT NOT NULL DEFAULT '',
            cleared_by TEXT NOT NULL DEFAULT '',
            cleared_at TEXT NOT NULL DEFAULT '',
            turnaround_hours INTEGER NOT NULL DEFAULT 0,
            sla_breached INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_quarantines_programme
            ON clinic_quarantines(programme_id, status, due_at);
        CREATE TABLE clinic_wearers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES clinic_sites(id),
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            wearer_code TEXT NOT NULL,
            role TEXT NOT NULL,
            size_code TEXT NOT NULL,
            sets_issued INTEGER NOT NULL,
            cycle_days INTEGER NOT NULL,
            last_exchange_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (programme_id, wearer_code)
        );
        CREATE INDEX idx_clinic_wearers_site ON clinic_wearers(site_id, status);
        CREATE TABLE clinic_visits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            unit_id INTEGER NOT NULL REFERENCES clinic_units(id),
            visit_on TEXT NOT NULL,
            carer_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            exchange_id INTEGER REFERENCES clinic_exchanges(id),
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_visits_programme ON clinic_visits(programme_id, status, visit_on);
        CREATE TABLE clinic_charge_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES clinic_charge_runs(id),
            programme_id INTEGER NOT NULL REFERENCES clinic_programmes(id),
            exchange_count INTEGER NOT NULL DEFAULT 0,
            piece_qty INTEGER NOT NULL DEFAULT 0,
            flagged_qty INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            minimum_applied INTEGER NOT NULL DEFAULT 0,
            surcharge_cents INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, programme_id)
        );
        CREATE INDEX idx_clinic_charge_lines_run ON clinic_charge_lines(run_id, programme_id);
        CREATE TABLE clinic_compliance_checks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES clinic_sites(id),
            scope TEXT NOT NULL DEFAULT 'all',
            checked_at TEXT NOT NULL,
            verdict TEXT NOT NULL DEFAULT 'pass',
            finding_count INTEGER NOT NULL DEFAULT 0,
            expired_pack_count INTEGER NOT NULL DEFAULT 0,
            overdue_quarantine_count INTEGER NOT NULL DEFAULT 0,
            par_shortfall_count INTEGER NOT NULL DEFAULT 0,
            due_wearer_count INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_compliance_site ON clinic_compliance_checks(site_id, verdict);
        CREATE TABLE clinic_compliance_findings (
            id INTEGER PRIMARY KEY,
            check_id INTEGER NOT NULL REFERENCES clinic_compliance_checks(id),
            finding_kind TEXT NOT NULL,
            ref_code TEXT NOT NULL,
            severity TEXT NOT NULL,
            detail TEXT NOT NULL
        );
        CREATE INDEX idx_clinic_findings_check
            ON clinic_compliance_findings(check_id, finding_kind);
        """,
    ),
)
