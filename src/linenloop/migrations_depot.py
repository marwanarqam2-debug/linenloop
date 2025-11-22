"""Schema migration v64: transport and warehousing laundry.

Depots and shift patterns, driver/warehouse uniform programmes and
issues, cold-chain programmes rated in milli-clo against a zone
band in deci-degrees with rotations and inspections, agency
onboarding kits whose deposit and balance reconcile, locker/shower
towel services counted against par, peak agency demand plans, and
a period charge run apportioning one total across depots exactly.
Money is integer USD cents, ratios basis points; worker, agency
and garment references are coded strings, not foreign keys.
"""

from __future__ import annotations

DEPOT_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        64,
        """
        CREATE TABLE depot_sites (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            region TEXT NOT NULL DEFAULT '',
            dock_doors INTEGER NOT NULL DEFAULT 0,
            yard_bays INTEGER NOT NULL DEFAULT 0,
            locker_count INTEGER NOT NULL DEFAULT 0,
            shower_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_sites_status ON depot_sites(status, kind);
        CREATE TABLE depot_shift_patterns (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            shift_minutes INTEGER NOT NULL,
            weekdays TEXT NOT NULL,
            headcount INTEGER NOT NULL,
            sets_per_person INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_shifts_depot
            ON depot_shift_patterns(depot_id, status, kind);
        CREATE TABLE depot_uniform_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            role_kind TEXT NOT NULL,
            name TEXT NOT NULL,
            sets_per_person INTEGER NOT NULL,
            wash_cycle_days INTEGER NOT NULL,
            garments_per_set INTEGER NOT NULL DEFAULT 0,
            weekly_set_charge_cents INTEGER NOT NULL DEFAULT 0,
            replacement_set_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_uniforms_depot
            ON depot_uniform_programmes(depot_id, status, role_kind);
        CREATE TABLE depot_uniform_lines (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES depot_uniform_programmes(id),
            garment_code TEXT NOT NULL,
            garment_name TEXT NOT NULL,
            qty_per_set INTEGER NOT NULL,
            weekly_unit_charge_cents INTEGER NOT NULL DEFAULT 0,
            replacement_unit_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (programme_id, garment_code)
        );
        CREATE INDEX idx_depot_uniform_lines_programme
            ON depot_uniform_lines(programme_id);
        CREATE TABLE depot_uniform_issues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES depot_uniform_programmes(id),
            worker_code TEXT NOT NULL,
            worker_name TEXT NOT NULL,
            size_code TEXT NOT NULL,
            sets_issued INTEGER NOT NULL,
            returned_sets INTEGER NOT NULL DEFAULT 0,
            lost_sets INTEGER NOT NULL DEFAULT 0,
            issued_on TEXT NOT NULL,
            due_back_on TEXT NOT NULL,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            loss_charge_cents INTEGER NOT NULL DEFAULT 0,
            waived_cents INTEGER NOT NULL DEFAULT 0,
            net_loss_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'issued',
            issued_by TEXT NOT NULL,
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_issues_programme
            ON depot_uniform_issues(programme_id, status, worker_code);
        CREATE TABLE depot_cold_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            name TEXT NOT NULL,
            zone_kind TEXT NOT NULL,
            temp_min_deci_c INTEGER NOT NULL,
            temp_max_deci_c INTEGER NOT NULL,
            required_clo_milli INTEGER NOT NULL,
            total_clo_milli INTEGER NOT NULL DEFAULT 0,
            rotation_minutes INTEGER NOT NULL,
            rest_minutes INTEGER NOT NULL,
            inspection_interval_days INTEGER NOT NULL,
            max_fail_bps INTEGER NOT NULL DEFAULT 0,
            weekly_charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_cold_depot
            ON depot_cold_programmes(depot_id, status, zone_kind);
        CREATE TABLE depot_cold_garments (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES depot_cold_programmes(id),
            garment_code TEXT NOT NULL,
            garment_name TEXT NOT NULL,
            clo_milli INTEGER NOT NULL,
            qty_per_wearer INTEGER NOT NULL DEFAULT 1,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (programme_id, garment_code)
        );
        CREATE INDEX idx_depot_cold_garments_programme
            ON depot_cold_garments(programme_id);
        CREATE TABLE depot_cold_rotations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES depot_cold_programmes(id),
            worker_code TEXT NOT NULL,
            shift_on TEXT NOT NULL,
            cycles INTEGER NOT NULL,
            exposure_minutes INTEGER NOT NULL,
            rest_minutes INTEGER NOT NULL DEFAULT 0,
            allowed_exposure_minutes INTEGER NOT NULL,
            required_rest_minutes INTEGER NOT NULL DEFAULT 0,
            excess_minutes INTEGER NOT NULL DEFAULT 0,
            rest_shortfall_minutes INTEGER NOT NULL DEFAULT 0,
            result TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            recorded_by TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (programme_id, worker_code, shift_on)
        );
        CREATE INDEX idx_depot_rotations_programme
            ON depot_cold_rotations(programme_id, result, shift_on);
        CREATE TABLE depot_cold_inspections (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES depot_cold_programmes(id),
            inspected_on TEXT NOT NULL,
            sample_count INTEGER NOT NULL,
            failed_count INTEGER NOT NULL DEFAULT 0,
            fail_bps INTEGER NOT NULL DEFAULT 0,
            result TEXT NOT NULL,
            next_due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            inspected_by TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_inspections_programme
            ON depot_cold_inspections(programme_id, inspected_on, next_due_on);
        CREATE TABLE depot_agency_kits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            agency_code TEXT NOT NULL,
            role_kind TEXT NOT NULL,
            name TEXT NOT NULL,
            stock_count INTEGER NOT NULL DEFAULT 0,
            deposit_cents INTEGER NOT NULL DEFAULT 0,
            garments_per_kit INTEGER NOT NULL DEFAULT 0,
            kit_charge_cents INTEGER NOT NULL DEFAULT 0,
            replacement_total_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_kits_depot
            ON depot_agency_kits(depot_id, status, agency_code);
        CREATE TABLE depot_agency_kit_lines (
            id INTEGER PRIMARY KEY,
            kit_id INTEGER NOT NULL REFERENCES depot_agency_kits(id),
            garment_code TEXT NOT NULL,
            garment_name TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_charge_cents INTEGER NOT NULL DEFAULT 0,
            replacement_unit_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (kit_id, garment_code)
        );
        CREATE INDEX idx_depot_kit_lines_kit ON depot_agency_kit_lines(kit_id);
        CREATE TABLE depot_agency_issues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kit_id INTEGER NOT NULL REFERENCES depot_agency_kits(id),
            worker_code TEXT NOT NULL,
            worker_name TEXT NOT NULL,
            agency_code TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            returned_on TEXT NOT NULL DEFAULT '',
            returned_garments INTEGER NOT NULL DEFAULT 0,
            missing_garments INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            deposit_cents INTEGER NOT NULL DEFAULT 0,
            missing_charge_cents INTEGER NOT NULL DEFAULT 0,
            deposit_applied_cents INTEGER NOT NULL DEFAULT 0,
            refund_cents INTEGER NOT NULL DEFAULT 0,
            balance_cents INTEGER NOT NULL DEFAULT 0,
            waived_cents INTEGER NOT NULL DEFAULT 0,
            net_balance_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'issued',
            issued_by TEXT NOT NULL,
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_agency_issues_kit
            ON depot_agency_issues(kit_id, status, worker_code);
        CREATE TABLE depot_welfare_services (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            service_kind TEXT NOT NULL,
            name TEXT NOT NULL,
            towel_stock INTEGER NOT NULL,
            towel_par INTEGER NOT NULL,
            weekly_charge_cents INTEGER NOT NULL DEFAULT 0,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            wash_cycle_days INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_welfare_depot
            ON depot_welfare_services(depot_id, status, service_kind);
        CREATE TABLE depot_welfare_counts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL REFERENCES depot_welfare_services(id),
            counted_on TEXT NOT NULL,
            clean_count INTEGER NOT NULL DEFAULT 0,
            soiled_count INTEGER NOT NULL DEFAULT 0,
            in_use_count INTEGER NOT NULL DEFAULT 0,
            accounted_count INTEGER NOT NULL DEFAULT 0,
            missing_count INTEGER NOT NULL DEFAULT 0,
            missing_charge_cents INTEGER NOT NULL DEFAULT 0,
            replenish_count INTEGER NOT NULL DEFAULT 0,
            result TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            counted_by TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_counts_service
            ON depot_welfare_counts(service_id, counted_on, result);
        CREATE TABLE depot_peak_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            kit_id INTEGER NOT NULL REFERENCES depot_agency_kits(id),
            name TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            base_headcount INTEGER NOT NULL,
            peak_headcount INTEGER NOT NULL,
            uplift_bps INTEGER NOT NULL DEFAULT 0,
            sets_per_person INTEGER NOT NULL DEFAULT 1,
            worker_weeks INTEGER NOT NULL DEFAULT 0,
            peak_workers INTEGER NOT NULL DEFAULT 0,
            total_sets INTEGER NOT NULL DEFAULT 0,
            total_charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            confirmed_by TEXT NOT NULL DEFAULT '',
            confirmed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_peak_depot
            ON depot_peak_plans(depot_id, status, period_start);
        CREATE TABLE depot_peak_lines (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES depot_peak_plans(id),
            week_start TEXT NOT NULL,
            agency_workers INTEGER NOT NULL,
            sets_needed INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (plan_id, week_start)
        );
        CREATE INDEX idx_depot_peak_lines_plan ON depot_peak_lines(plan_id, week_start);
        CREATE TABLE depot_charge_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_depot_charge_runs_period
            ON depot_charge_runs(period_end, status);
        CREATE TABLE depot_charge_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES depot_charge_runs(id),
            depot_id INTEGER NOT NULL REFERENCES depot_sites(id),
            depot_code TEXT NOT NULL,
            weight INTEGER NOT NULL,
            share_bps INTEGER NOT NULL DEFAULT 0,
            amount_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, depot_id)
        );
        CREATE INDEX idx_depot_charge_lines_run ON depot_charge_lines(run_id);
        """,
    ),
)
