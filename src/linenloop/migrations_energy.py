"""Schema migration v36: energy and utilities optimisation.

Tariffs carry time-of-use bands plus demand and standing charges, so a
bill can be re-derived from meter intervals rather than trusted from a
supplier invoice. Every optimisation (load shift, heat recovery,
water reuse, demand-response settlement, abatement curve) persists as
a coded run with its inputs and headline results; detail lives in
child rows. Units are integers throughout: milli-kWh, milli-kW,
millicents per kWh, litres, deci-degrees Celsius, basis points, and
money in USD cents. No REAL columns: effectiveness, concentrations
and payback all have exact integer forms at these resolutions.
"""

from __future__ import annotations

ENERGY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        36,
        """
        CREATE TABLE energy_tariffs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            kind TEXT NOT NULL,
            supplier TEXT NOT NULL DEFAULT '',
            demand_millicents_per_kw INTEGER NOT NULL DEFAULT 0,
            standing_cents_per_day INTEGER NOT NULL DEFAULT 0,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE tariff_bands (
            id INTEGER PRIMARY KEY,
            tariff_id INTEGER NOT NULL REFERENCES energy_tariffs(id),
            name TEXT NOT NULL,
            weekday_mask INTEGER NOT NULL,
            start_minute INTEGER NOT NULL,
            end_minute INTEGER NOT NULL,
            millicents_per_kwh INTEGER NOT NULL,
            UNIQUE (tariff_id, name)
        );
        CREATE INDEX idx_tariff_bands_tariff ON tariff_bands(tariff_id, start_minute);
        CREATE TABLE tariff_comparisons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            meter_id INTEGER NOT NULL REFERENCES meters(id),
            tariff_a_id INTEGER NOT NULL REFERENCES energy_tariffs(id),
            tariff_b_id INTEGER NOT NULL REFERENCES energy_tariffs(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            consumption_milli_kwh INTEGER NOT NULL,
            peak_milli_kw INTEGER NOT NULL,
            cost_a_cents INTEGER NOT NULL,
            cost_b_cents INTEGER NOT NULL,
            cheaper_code TEXT NOT NULL,
            savings_cents INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_tariff_comparisons_meter ON tariff_comparisons(meter_id);
        CREATE TABLE shift_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            tariff_id INTEGER NOT NULL REFERENCES energy_tariffs(id),
            planned_for TEXT NOT NULL,
            slot_minutes INTEGER NOT NULL,
            capacity_milli_kw INTEGER,
            jobs_n INTEGER NOT NULL,
            baseline_cost_cents INTEGER NOT NULL,
            optimised_cost_cents INTEGER NOT NULL,
            savings_cents INTEGER NOT NULL,
            baseline_peak_milli_kw INTEGER NOT NULL,
            optimised_peak_milli_kw INTEGER NOT NULL,
            method TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE shift_plan_jobs (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES shift_plans(id),
            job_code TEXT NOT NULL,
            earliest_minute INTEGER NOT NULL,
            latest_finish_minute INTEGER NOT NULL,
            duration_minutes INTEGER NOT NULL,
            power_milli_kw INTEGER NOT NULL,
            baseline_start_minute INTEGER NOT NULL,
            chosen_start_minute INTEGER NOT NULL,
            energy_milli_kwh INTEGER NOT NULL,
            UNIQUE (plan_id, job_code)
        );
        CREATE INDEX idx_shift_plan_jobs_plan ON shift_plan_jobs(plan_id);
        CREATE TABLE heat_exchangers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            effectiveness_bps INTEGER NOT NULL,
            fouling_derate_bps INTEGER NOT NULL DEFAULT 0,
            capex_cents INTEGER NOT NULL DEFAULT 0,
            annual_opex_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'proposed',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE heat_recovery_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            exchanger_id INTEGER NOT NULL REFERENCES heat_exchangers(id),
            hot_litres_per_day INTEGER NOT NULL,
            cold_litres_per_day INTEGER NOT NULL,
            hot_in_deci_c INTEGER NOT NULL,
            cold_in_deci_c INTEGER NOT NULL,
            operating_days INTEGER NOT NULL,
            max_milli_kwh INTEGER NOT NULL,
            recovered_milli_kwh INTEGER NOT NULL,
            hot_out_deci_c INTEGER NOT NULL,
            cold_out_deci_c INTEGER NOT NULL,
            fuel_saved_milli_kwh INTEGER NOT NULL,
            annual_saving_cents INTEGER NOT NULL,
            payback_months INTEGER,
            npv_cents INTEGER NOT NULL,
            actor TEXT NOT NULL,
            params TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_heat_runs_exchanger ON heat_recovery_runs(exchanger_id);
        CREATE TABLE reclaim_tanks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            capacity_litres INTEGER NOT NULL,
            reclaim_bps INTEGER NOT NULL,
            treatment_removal_bps INTEGER NOT NULL DEFAULT 0,
            max_conc_milli_mg_l INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE water_reuse_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            tank_id INTEGER NOT NULL REFERENCES reclaim_tanks(id),
            days INTEGER NOT NULL,
            rinse_litres_per_day INTEGER NOT NULL,
            demand_litres_per_day INTEGER NOT NULL,
            inflow_conc_milli_mg_l INTEGER NOT NULL,
            reused_litres INTEGER NOT NULL,
            freshwater_litres INTEGER NOT NULL,
            baseline_freshwater_litres INTEGER NOT NULL,
            freshwater_saved_litres INTEGER NOT NULL,
            overflow_litres INTEGER NOT NULL,
            blowdown_litres INTEGER NOT NULL,
            final_level_litres INTEGER NOT NULL,
            final_conc_milli_mg_l INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_water_runs_tank ON water_reuse_runs(tank_id);
        CREATE TABLE water_reuse_days (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES water_reuse_runs(id),
            day_index INTEGER NOT NULL,
            inflow_litres INTEGER NOT NULL,
            reused_litres INTEGER NOT NULL,
            freshwater_litres INTEGER NOT NULL,
            overflow_litres INTEGER NOT NULL,
            blowdown_litres INTEGER NOT NULL,
            level_litres INTEGER NOT NULL,
            conc_milli_mg_l INTEGER NOT NULL,
            UNIQUE (run_id, day_index)
        );
        CREATE INDEX idx_water_days_run ON water_reuse_days(run_id, day_index);
        CREATE TABLE dr_events (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            meter_id INTEGER REFERENCES meters(id),
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            committed_milli_kw INTEGER NOT NULL,
            incentive_millicents_per_kwh INTEGER NOT NULL,
            penalty_millicents_per_kwh INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            baseline_milli_kwh INTEGER,
            actual_milli_kwh INTEGER,
            curtailed_milli_kwh INTEGER,
            performance_bps INTEGER,
            incentive_cents INTEGER,
            penalty_cents INTEGER,
            net_cents INTEGER,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            settled_at TEXT
        );
        CREATE INDEX idx_dr_events_window ON dr_events(window_start, status);
        CREATE TABLE abatement_measures (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            capex_cents INTEGER NOT NULL,
            annual_opex_cents INTEGER NOT NULL DEFAULT 0,
            lifetime_years INTEGER NOT NULL,
            abatement_kg_per_year INTEGER NOT NULL,
            energy_saved_milli_kwh_per_year INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'proposed',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE abatement_curve_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            discount_bps INTEGER NOT NULL,
            energy_millicents_per_kwh INTEGER NOT NULL,
            target_kg INTEGER,
            measures_n INTEGER NOT NULL,
            total_abatement_kg INTEGER NOT NULL,
            negative_cost_kg INTEGER NOT NULL,
            selected_kg INTEGER NOT NULL,
            selected_capex_cents INTEGER NOT NULL,
            marginal_cents_per_tonne INTEGER,
            target_reached INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE abatement_curve_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES abatement_curve_runs(id),
            measure_id INTEGER NOT NULL REFERENCES abatement_measures(id),
            rank INTEGER NOT NULL,
            annual_cost_cents INTEGER NOT NULL,
            cents_per_tonne INTEGER NOT NULL,
            cumulative_kg INTEGER NOT NULL,
            cumulative_cost_cents INTEGER NOT NULL,
            selected INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, measure_id)
        );
        CREATE INDEX idx_abatement_lines_run ON abatement_curve_lines(run_id, rank);
        """,
    ),
)
