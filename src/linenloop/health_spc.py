"""Doctor checks for the SPC round.

Failures are broken invariants the domain enforces on write --
a gauge whose resolution cannot discriminate its tolerance, a
passing certificate whose as-left error exceeds that tolerance,
frozen chart limits that are not centre plus or minus three
sigma of the mean or were frozen by their own creator, subgroup
means and ranges that disagree with their readings, signal
counts that disagree with signal rows, capability indices out
of order (Cpk above Cp) or verdicts outside their bands, gauge
R&R and bias verdicts outside the AIAG bands, audit scores that
do not reconcile to their sections, scorecard composites that
do not follow the 50/30/20 weights, closed NCRs without root
cause or closed by their raiser. Warnings are states an
operator should clear: charts still in baseline, active gauges
with no certificate, studies still collecting, audits and
scorecards unfinished, NCRs still open.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "spc_gauges",
        "spc_gauge_terms",
        "SELECT COUNT(*) AS n FROM spc_gauges"
        " WHERE resolution_milli <= 0 OR tolerance_milli < 0"
        " OR (tolerance_milli > 0 AND resolution_milli * 10 > tolerance_milli)",
        "gauges resolve at most a tenth of their tolerance",
        "{n} gauge(s) with impossible resolution or tolerance",
    ),
    fail(
        "spc_calibrations",
        "spc_calibration_bounds",
        "SELECT COUNT(*) AS n FROM spc_calibrations c"
        " JOIN spc_gauges g ON g.id = c.gauge_id"
        " WHERE c.due_on < c.calibrated_on OR c.uncertainty_milli < 0"
        " OR c.cost_cents < 0"
        " OR (c.result = 'pass' AND g.tolerance_milli > 0"
        "     AND ABS(c.as_left_error_milli) > g.tolerance_milli)",
        "certificates are in date order and passes are within tolerance",
        "{n} calibration certificate(s) with impossible bounds",
    ),
    fail(
        "spc_charts",
        "spc_chart_spec",
        "SELECT COUNT(*) AS n FROM spc_charts"
        " WHERE subgroup_size < 1 OR chart_kind NOT IN ('variables', 'p')"
        " OR (has_spec = 1 AND usl_milli <= lsl_milli)",
        "charts carry possible subgroup sizes and specifications",
        "{n} control chart(s) with impossible terms",
    ),
    fail(
        "spc_charts",
        "spc_chart_frozen_limits",
        "SELECT COUNT(*) AS n FROM spc_charts"
        " WHERE status IN ('active', 'suspended') AND ("
        " frozen_by = '' OR LOWER(frozen_by) = LOWER(created_by)"
        " OR frozen_on = '' OR baseline_subgroups < 5"
        " OR (chart_kind = 'variables' AND (sigma_mean_milli <= 0"
        "     OR ucl_milli <> center_milli + 3 * sigma_mean_milli"
        "     OR lcl_milli <> center_milli - 3 * sigma_mean_milli))"
        " OR (chart_kind = 'p' AND (baseline_inspected <= 0"
        "     OR baseline_defects < 0"
        "     OR baseline_defects > baseline_inspected)))",
        "frozen limits are centre plus/minus three sigma, second-person",
        "{n} chart(s) whose frozen limits do not reconcile",
    ),
    fail(
        "spc_subgroups",
        "spc_subgroup_arithmetic",
        "SELECT COUNT(*) AS n FROM spc_subgroups s"
        " JOIN spc_charts c ON c.id = s.chart_id"
        " WHERE s.sample_count <= 0"
        " OR (c.chart_kind = 'variables' AND s.sample_count <> c.subgroup_size)"
        " OR (c.chart_kind = 'p' AND (s.defects < 0 OR s.defects > s.sample_count))"
        " OR s.signal_count <> (SELECT COUNT(*) FROM spc_signals g"
        "     WHERE g.subgroup_id = s.id)"
        " OR (s.phase = 'baseline' AND s.signal_count > 0)",
        "subgroups match their chart shape and signal counts",
        "{n} subgroup(s) with inexact shape or signal count",
    ),
    fail(
        "spc_subgroup_readings",
        "spc_subgroup_readings_reconcile",
        "SELECT COUNT(*) AS n FROM spc_subgroups s"
        " JOIN spc_charts c ON c.id = s.chart_id"
        " WHERE c.chart_kind = 'variables' AND ("
        " s.sample_count <> (SELECT COUNT(*) FROM spc_subgroup_readings r"
        "     WHERE r.subgroup_id = s.id)"
        " OR s.sum_milli <> COALESCE((SELECT SUM(value_milli)"
        "     FROM spc_subgroup_readings r WHERE r.subgroup_id = s.id), 0)"
        " OR s.range_milli <> COALESCE((SELECT MAX(value_milli) - MIN(value_milli)"
        "     FROM spc_subgroup_readings r WHERE r.subgroup_id = s.id), 0)"
        " OR 2 * ABS(s.mean_milli * s.sample_count - s.sum_milli) > s.sample_count)",
        "subgroup sums, means and ranges follow their readings",
        "{n} subgroup(s) that do not reconcile to their readings",
    ),
    fail(
        "spc_signals",
        "spc_signal_rules",
        "SELECT COUNT(*) AS n FROM spc_signals WHERE rule NOT IN ("
        "'rule1_beyond_3sigma', 'rule2_run_9', 'rule3_trend_6',"
        " 'rule4_alternating_14', 'rule5_two_of_three_zone_a',"
        " 'rule6_four_of_five_zone_b', 'rule7_fifteen_zone_c',"
        " 'rule8_eight_beyond_zone_c')",
        "signals name Nelson rules",
        "{n} signal(s) naming an unknown rule",
    ),
    fail(
        "spc_capability_studies",
        "spc_capability_indices",
        "SELECT COUNT(*) AS n FROM spc_capability_studies"
        " WHERE usl_milli <= lsl_milli OR sample_count < 2"
        " OR sigma_within_milli <= 0 OR sigma_overall_milli <= 0"
        " OR cpk_milli > cp_milli OR ppk_milli > pp_milli"
        " OR cpk_milli <> MIN(cpu_milli, cpl_milli)"
        " OR observed_ppm < 0 OR observed_ppm > 1000000"
        " OR verdict <> CASE WHEN cpk_milli >= 1330 THEN 'capable'"
        "     WHEN cpk_milli >= 1000 THEN 'marginal' ELSE 'not_capable' END"
        " OR sample_count <> (SELECT COUNT(*) FROM spc_capability_readings r"
        "     WHERE r.study_id = spc_capability_studies.id)",
        "capability indices are ordered and verdicts follow Cpk",
        "{n} capability study(ies) with inexact indices or verdict",
    ),
    fail(
        "spc_capability_studies",
        "spc_capability_second_person",
        "SELECT COUNT(*) AS n FROM spc_capability_studies"
        " WHERE status = 'approved'"
        " AND (approved_by = '' OR LOWER(approved_by) = LOWER(studied_by))",
        "capability studies are approved by a second person",
        "{n} capability study(ies) approved by their author",
    ),
    fail(
        "spc_msa_studies",
        "spc_msa_verdict",
        "SELECT COUNT(*) AS n FROM spc_msa_studies"
        " WHERE status IN ('analysed', 'approved') AND ("
        " grr_bps < 0 OR grr_bps > 10000 OR ndc < 0 OR ndc > 99"
        " OR part_count < 2 OR operator_count < 2 OR trial_count < 2"
        " OR verdict <> CASE"
        "     WHEN MAX(grr_bps, CASE WHEN tolerance_milli > 0"
        "         THEN grr_tolerance_bps ELSE 0 END) < 1000 THEN 'acceptable'"
        "     WHEN MAX(grr_bps, CASE WHEN tolerance_milli > 0"
        "         THEN grr_tolerance_bps ELSE 0 END) <= 3000 THEN 'marginal'"
        "     ELSE 'unacceptable' END"
        " OR part_count * operator_count * trial_count <>"
        "     (SELECT COUNT(*) FROM spc_msa_readings r"
        "      WHERE r.study_id = spc_msa_studies.id))",
        "gauge R&R verdicts follow the AIAG bands and design size",
        "{n} gauge R&R study(ies) with inexact verdict or design",
    ),
    fail(
        "spc_msa_studies",
        "spc_msa_second_person",
        "SELECT COUNT(*) AS n FROM spc_msa_studies"
        " WHERE status = 'approved'"
        " AND (approved_by = '' OR LOWER(approved_by) = LOWER(analysed_by))",
        "gauge R&R studies are approved by a second person",
        "{n} gauge R&R study(ies) approved by their analyst",
    ),
    fail(
        "spc_bias_studies",
        "spc_bias_verdict",
        "SELECT COUNT(*) AS n FROM spc_bias_studies"
        " WHERE status = 'analysed' AND (level_count < 3 OR reading_count < 6"
        " OR reading_count <> (SELECT COUNT(*) FROM spc_bias_readings r"
        "     WHERE r.study_id = spc_bias_studies.id)"
        " OR (tolerance_milli > 0 AND verdict <> CASE"
        "     WHEN MAX(max_bias_bps, linearity_bps) <= 1000 THEN 'acceptable'"
        "     WHEN MAX(max_bias_bps, linearity_bps) <= 3000 THEN 'marginal'"
        "     ELSE 'unacceptable' END)"
        " OR (tolerance_milli = 0 AND verdict <> 'unrated'))",
        "bias verdicts follow the tolerance bands",
        "{n} bias study(ies) with inexact verdict or design",
    ),
    fail(
        "spc_supplier_audits",
        "spc_audit_score",
        "SELECT COUNT(*) AS n FROM spc_supplier_audits a"
        " WHERE EXISTS (SELECT 1 FROM spc_audit_sections s WHERE s.audit_id = a.id)"
        " AND a.score_bps <> (20000 * (SELECT SUM(earned_points)"
        "     FROM spc_audit_sections s WHERE s.audit_id = a.id)"
        "   + (SELECT SUM(possible_points) FROM spc_audit_sections s"
        "      WHERE s.audit_id = a.id))"
        "  / (2 * (SELECT SUM(possible_points) FROM spc_audit_sections s"
        "      WHERE s.audit_id = a.id))",
        "audit scores reconcile to their sections",
        "{n} supplier audit(s) whose score does not reconcile",
    ),
    fail(
        "spc_supplier_audits",
        "spc_audit_closure",
        "SELECT COUNT(*) AS n FROM spc_supplier_audits"
        " WHERE status = 'closed' AND (closed_by = ''"
        " OR LOWER(closed_by) = LOWER(created_by) OR grade = ''"
        " OR ((critical_count > 0 OR grade IN ('C', 'D'))"
        "     AND corrective_action = '')"
        " OR (critical_count >= 3 AND grade <> 'D')"
        " OR (critical_count >= 1 AND grade IN ('A', 'B')))",
        "closed audits are second-person, graded and capped by findings",
        "{n} closed audit(s) breaking closure rules",
    ),
    fail(
        "spc_scorecards",
        "spc_scorecard_arithmetic",
        "SELECT COUNT(*) AS n FROM spc_scorecards"
        " WHERE lots_received <= 0 OR lots_rejected > lots_received"
        " OR units_received <= 0 OR defects > units_received"
        " OR deliveries <= 0 OR deliveries_on_time > deliveries"
        " OR ppm <> (2000000 * defects + units_received) / (2 * units_received)"
        " OR composite_bps <> CASE WHEN audit_code = ''"
        "     THEN (2 * (5 * quality_bps + 3 * delivery_bps) + 8) / 16"
        "     ELSE (2 * (5 * quality_bps + 3 * delivery_bps + 2 * audit_bps) + 10) / 20"
        "     END"
        " OR grade <> CASE WHEN composite_bps >= 9000 THEN 'A'"
        "     WHEN composite_bps >= 8000 THEN 'B'"
        "     WHEN composite_bps >= 7000 THEN 'C' ELSE 'D' END",
        "scorecard ppm, composite and grade follow their inputs",
        "{n} scorecard(s) with inexact arithmetic",
    ),
    fail(
        "spc_scorecards",
        "spc_scorecard_second_person",
        "SELECT COUNT(*) AS n FROM spc_scorecards"
        " WHERE status = 'finalised'"
        " AND (finalised_by = '' OR LOWER(finalised_by) = LOWER(created_by))",
        "scorecards are finalised by a second person",
        "{n} scorecard(s) finalised by their author",
    ),
    fail(
        "spc_ncrs",
        "spc_ncr_bounds",
        "SELECT COUNT(*) AS n FROM spc_ncrs"
        " WHERE qty_affected <= 0 OR cost_cents < 0"
        " OR (supplier_code = '' AND process_code = '')"
        " OR (due_on <> '' AND due_on < opened_on)"
        " OR (status = 'closed' AND (root_cause = '' OR closed_by = ''"
        "     OR LOWER(closed_by) = LOWER(created_by)"
        "     OR closed_on < opened_on))",
        "NCRs are bounded and closures carry root cause, second-person",
        "{n} nonconformance record(s) with impossible bounds",
    ),
    warn(
        "spc_charts",
        "spc_charts_baseline",
        "SELECT COUNT(*) AS n FROM spc_charts WHERE status IN ('draft', 'baseline')",
        "no charts left without frozen limits",
        "{n} chart(s) still without frozen limits",
    ),
    warn(
        "spc_gauges",
        "spc_gauges_uncalibrated",
        "SELECT COUNT(*) AS n FROM spc_gauges g WHERE g.status = 'active'"
        " AND NOT EXISTS (SELECT 1 FROM spc_calibrations c"
        "  WHERE c.gauge_id = g.id AND c.status = 'recorded')",
        "every active gauge carries a calibration certificate",
        "{n} active gauge(s) with no calibration certificate",
    ),
    warn(
        "spc_msa_studies",
        "spc_studies_collecting",
        "SELECT (SELECT COUNT(*) FROM spc_msa_studies WHERE status = 'collecting')"
        " + (SELECT COUNT(*) FROM spc_bias_studies WHERE status = 'collecting') AS n",
        "no measurement studies left collecting",
        "{n} measurement study(ies) left collecting",
    ),
    warn(
        "spc_supplier_audits",
        "spc_audits_open",
        "SELECT COUNT(*) AS n FROM spc_supplier_audits WHERE status IN ('planned', 'conducted')",
        "no supplier audits left open",
        "{n} supplier audit(s) left open",
    ),
    warn(
        "spc_scorecards",
        "spc_scorecards_draft",
        "SELECT COUNT(*) AS n FROM spc_scorecards WHERE status = 'draft'",
        "no scorecards left in draft",
        "{n} scorecard(s) left in draft",
    ),
    warn(
        "spc_ncrs",
        "spc_ncrs_open",
        "SELECT COUNT(*) AS n FROM spc_ncrs WHERE status IN ('open', 'containment', 'corrective')",
        "no nonconformances left open",
        "{n} nonconformance(s) left open",
    ),
)


def spc_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
