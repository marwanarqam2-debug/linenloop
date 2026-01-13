"""Schema migration v66: quality II -- statistical process control.

Quality I inspected lots and recorded defects; it never asked
whether the process itself is stable, capable, or even measured
honestly. This round adds that layer: control charts (variables
subgroups and p-charts) whose Phase I limits are frozen by a
second person and whose monitoring subgroups are judged by the
Nelson run rules, capability studies (Cp/Cpk/Pp/Ppk) computed in
exact rational arithmetic, measurement system analysis (crossed
gauge R&R by ANOVA variance components, bias and linearity
against reference standards), a gauge registry with calibration
certificates linked to the studies that rely on them, supplier
quality audits and weighted scorecards, and nonconformance
records with Pareto and monthly trending.

Measurements are integer milli-units (a reading of 12500 is
12.500 of the chart's unit), money is integer USD cents, ratios
are basis points and capability indices are stored in
milli-index units (1330 is 1.330). Variances stay exact
fractions until the one presentation rounding; no float is ever
stored. Process, supplier and operator references are coded
strings validated in the domain, not foreign keys, so a chart or
scorecard survives independently of the operational records it
summarises, exactly as a quality record would.
"""

from __future__ import annotations

SPC_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        66,
        """
        CREATE TABLE spc_gauges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            gauge_kind TEXT NOT NULL,
            serial_no TEXT NOT NULL,
            resolution_milli INTEGER NOT NULL,
            tolerance_milli INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_gauges_status ON spc_gauges(status, gauge_kind);
        CREATE TABLE spc_calibrations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            gauge_id INTEGER NOT NULL REFERENCES spc_gauges(id),
            cert_no TEXT NOT NULL,
            lab TEXT NOT NULL,
            calibrated_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            as_found_error_milli INTEGER NOT NULL DEFAULT 0,
            as_left_error_milli INTEGER NOT NULL DEFAULT 0,
            uncertainty_milli INTEGER NOT NULL DEFAULT 0,
            result TEXT NOT NULL DEFAULT 'pass',
            cost_cents INTEGER NOT NULL DEFAULT 0,
            msa_study_code TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (gauge_id, cert_no)
        );
        CREATE INDEX idx_spc_calibrations_gauge ON spc_calibrations(gauge_id, due_on);
        CREATE TABLE spc_charts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            process_code TEXT NOT NULL,
            characteristic TEXT NOT NULL,
            unit TEXT NOT NULL,
            chart_kind TEXT NOT NULL DEFAULT 'variables',
            subgroup_size INTEGER NOT NULL DEFAULT 5,
            gauge_id INTEGER REFERENCES spc_gauges(id),
            has_spec INTEGER NOT NULL DEFAULT 0, lsl_milli INTEGER NOT NULL DEFAULT 0,
            usl_milli INTEGER NOT NULL DEFAULT 0, target_milli INTEGER NOT NULL DEFAULT 0,
            center_milli INTEGER NOT NULL DEFAULT 0, sigma_milli INTEGER NOT NULL DEFAULT 0,
            sigma_mean_milli INTEGER NOT NULL DEFAULT 0, ucl_milli INTEGER NOT NULL DEFAULT 0,
            lcl_milli INTEGER NOT NULL DEFAULT 0, center_bps INTEGER NOT NULL DEFAULT 0,
            baseline_subgroups INTEGER NOT NULL DEFAULT 0,
            baseline_defects INTEGER NOT NULL DEFAULT 0,
            baseline_inspected INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            frozen_on TEXT NOT NULL DEFAULT '',
            frozen_by TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_charts_process ON spc_charts(process_code, status);
        CREATE TABLE spc_subgroups (
            id INTEGER PRIMARY KEY,
            chart_id INTEGER NOT NULL REFERENCES spc_charts(id),
            seq INTEGER NOT NULL,
            taken_on TEXT NOT NULL,
            phase TEXT NOT NULL DEFAULT 'baseline',
            sample_count INTEGER NOT NULL,
            sum_milli INTEGER NOT NULL DEFAULT 0, mean_milli INTEGER NOT NULL DEFAULT 0,
            range_milli INTEGER NOT NULL DEFAULT 0, defects INTEGER NOT NULL DEFAULT 0,
            defect_bps INTEGER NOT NULL DEFAULT 0, signal_count INTEGER NOT NULL DEFAULT 0,
            UNIQUE (chart_id, seq)
        );
        CREATE INDEX idx_spc_subgroups_chart ON spc_subgroups(chart_id, phase, seq);
        CREATE TABLE spc_subgroup_readings (
            id INTEGER PRIMARY KEY,
            subgroup_id INTEGER NOT NULL REFERENCES spc_subgroups(id),
            position INTEGER NOT NULL,
            value_milli INTEGER NOT NULL,
            UNIQUE (subgroup_id, position)
        );
        CREATE INDEX idx_spc_subgroup_readings_sub ON spc_subgroup_readings(subgroup_id, position);
        CREATE TABLE spc_signals (
            id INTEGER PRIMARY KEY,
            chart_id INTEGER NOT NULL REFERENCES spc_charts(id),
            subgroup_id INTEGER NOT NULL REFERENCES spc_subgroups(id),
            rule TEXT NOT NULL,
            side TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            UNIQUE (subgroup_id, rule, side)
        );
        CREATE INDEX idx_spc_signals_chart ON spc_signals(chart_id, rule);
        CREATE TABLE spc_capability_studies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            chart_id INTEGER REFERENCES spc_charts(id),
            process_code TEXT NOT NULL,
            lsl_milli INTEGER NOT NULL,
            usl_milli INTEGER NOT NULL,
            sample_count INTEGER NOT NULL DEFAULT 0, subgroup_count INTEGER NOT NULL DEFAULT 0,
            mean_milli INTEGER NOT NULL DEFAULT 0, sigma_within_milli INTEGER NOT NULL DEFAULT 0,
            sigma_overall_milli INTEGER NOT NULL DEFAULT 0, cp_milli INTEGER NOT NULL DEFAULT 0,
            cpu_milli INTEGER NOT NULL DEFAULT 0, cpl_milli INTEGER NOT NULL DEFAULT 0,
            cpk_milli INTEGER NOT NULL DEFAULT 0, pp_milli INTEGER NOT NULL DEFAULT 0,
            ppk_milli INTEGER NOT NULL DEFAULT 0, observed_ppm INTEGER NOT NULL DEFAULT 0,
            verdict TEXT NOT NULL DEFAULT 'not_capable',
            status TEXT NOT NULL DEFAULT 'recorded',
            studied_on TEXT NOT NULL,
            studied_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_capability_process
            ON spc_capability_studies(process_code, status, studied_on);
        CREATE TABLE spc_capability_readings (
            id INTEGER PRIMARY KEY,
            study_id INTEGER NOT NULL REFERENCES spc_capability_studies(id),
            subgroup_no INTEGER NOT NULL,
            position INTEGER NOT NULL,
            value_milli INTEGER NOT NULL,
            UNIQUE (study_id, subgroup_no, position)
        );
        CREATE INDEX idx_spc_capability_readings_study
            ON spc_capability_readings(study_id, subgroup_no, position);
        CREATE TABLE spc_msa_studies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            gauge_id INTEGER NOT NULL REFERENCES spc_gauges(id),
            characteristic TEXT NOT NULL,
            tolerance_milli INTEGER NOT NULL DEFAULT 0, part_count INTEGER NOT NULL DEFAULT 0,
            operator_count INTEGER NOT NULL DEFAULT 0, trial_count INTEGER NOT NULL DEFAULT 0,
            ev_milli INTEGER NOT NULL DEFAULT 0, av_milli INTEGER NOT NULL DEFAULT 0,
            grr_milli INTEGER NOT NULL DEFAULT 0, pv_milli INTEGER NOT NULL DEFAULT 0,
            tv_milli INTEGER NOT NULL DEFAULT 0, grr_bps INTEGER NOT NULL DEFAULT 0,
            grr_tolerance_bps INTEGER NOT NULL DEFAULT 0, ndc INTEGER NOT NULL DEFAULT 0,
            verdict TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'collecting',
            studied_on TEXT NOT NULL,
            analysed_by TEXT NOT NULL DEFAULT '',
            analysed_on TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_msa_gauge ON spc_msa_studies(gauge_id, status);
        CREATE TABLE spc_msa_readings (
            id INTEGER PRIMARY KEY,
            study_id INTEGER NOT NULL REFERENCES spc_msa_studies(id),
            part_no INTEGER NOT NULL,
            operator_code TEXT NOT NULL,
            trial_no INTEGER NOT NULL,
            value_milli INTEGER NOT NULL,
            UNIQUE (study_id, part_no, operator_code, trial_no)
        );
        CREATE INDEX idx_spc_msa_readings_study
            ON spc_msa_readings(study_id, part_no, operator_code, trial_no);
        CREATE TABLE spc_bias_studies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            gauge_id INTEGER NOT NULL REFERENCES spc_gauges(id),
            characteristic TEXT NOT NULL,
            tolerance_milli INTEGER NOT NULL DEFAULT 0, level_count INTEGER NOT NULL DEFAULT 0,
            reading_count INTEGER NOT NULL DEFAULT 0, slope_bps INTEGER NOT NULL DEFAULT 0,
            intercept_milli INTEGER NOT NULL DEFAULT 0,
            max_abs_bias_milli INTEGER NOT NULL DEFAULT 0,
            max_bias_bps INTEGER NOT NULL DEFAULT 0, linearity_milli INTEGER NOT NULL DEFAULT 0,
            linearity_bps INTEGER NOT NULL DEFAULT 0,
            verdict TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'collecting',
            studied_on TEXT NOT NULL,
            analysed_by TEXT NOT NULL DEFAULT '',
            analysed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_bias_gauge ON spc_bias_studies(gauge_id, status);
        CREATE TABLE spc_bias_readings (
            id INTEGER PRIMARY KEY,
            study_id INTEGER NOT NULL REFERENCES spc_bias_studies(id),
            reference_milli INTEGER NOT NULL,
            trial_no INTEGER NOT NULL,
            value_milli INTEGER NOT NULL,
            UNIQUE (study_id, reference_milli, trial_no)
        );
        CREATE INDEX idx_spc_bias_readings_study
            ON spc_bias_readings(study_id, reference_milli, trial_no);
        CREATE TABLE spc_supplier_audits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_code TEXT NOT NULL,
            audit_kind TEXT NOT NULL,
            auditor TEXT NOT NULL,
            audited_on TEXT NOT NULL,
            score_bps INTEGER NOT NULL DEFAULT 0,
            grade TEXT NOT NULL DEFAULT '',
            critical_count INTEGER NOT NULL DEFAULT 0, major_count INTEGER NOT NULL DEFAULT 0,
            minor_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'planned',
            corrective_action TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_audits_supplier
            ON spc_supplier_audits(supplier_code, status, audited_on);
        CREATE TABLE spc_audit_sections (
            id INTEGER PRIMARY KEY,
            audit_id INTEGER NOT NULL REFERENCES spc_supplier_audits(id),
            section TEXT NOT NULL,
            earned_points INTEGER NOT NULL,
            possible_points INTEGER NOT NULL,
            UNIQUE (audit_id, section)
        );
        CREATE INDEX idx_spc_audit_sections_audit ON spc_audit_sections(audit_id, section);
        CREATE TABLE spc_scorecards (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_code TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            lots_received INTEGER NOT NULL DEFAULT 0, lots_rejected INTEGER NOT NULL DEFAULT 0,
            units_received INTEGER NOT NULL DEFAULT 0, defects INTEGER NOT NULL DEFAULT 0,
            ppm INTEGER NOT NULL DEFAULT 0, quality_bps INTEGER NOT NULL DEFAULT 0,
            deliveries INTEGER NOT NULL DEFAULT 0, deliveries_on_time INTEGER NOT NULL DEFAULT 0,
            delivery_bps INTEGER NOT NULL DEFAULT 0,
            audit_code TEXT NOT NULL DEFAULT '',
            audit_bps INTEGER NOT NULL DEFAULT 0, composite_bps INTEGER NOT NULL DEFAULT 0,
            grade TEXT NOT NULL DEFAULT '',
            cost_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (supplier_code, period_start, period_end)
        );
        CREATE INDEX idx_spc_scorecards_supplier
            ON spc_scorecards(supplier_code, period_end, status);
        CREATE TABLE spc_ncrs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL,
            supplier_code TEXT NOT NULL DEFAULT '',
            process_code TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'major',
            qty_affected INTEGER NOT NULL DEFAULT 1,
            cost_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            opened_on TEXT NOT NULL,
            owner TEXT NOT NULL,
            due_on TEXT NOT NULL DEFAULT '',
            root_cause TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_spc_ncrs_status ON spc_ncrs(status, category, opened_on);
        CREATE INDEX idx_spc_ncrs_supplier ON spc_ncrs(supplier_code, status, opened_on);
        """,
    ),
)
