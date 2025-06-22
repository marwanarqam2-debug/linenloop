"""Doctor checks for the smart plant.

Failures are broken invariants the domain enforces on write --
import counters that do not mirror their readings and failures,
readings outside their sensor's plausible range, rollups that do
not recompute from the readings in their bucket, calibration
arithmetic that does not chain, alerts whose value never breached,
work orders on a different machine than their model, twin links
running backwards or over-subscribed, snapshots whose lines do not
sum to their header. Warnings are states an operator should clear:
degraded sensors, partial imports, open critical alerts.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "smartplant_import_batches",
        "smartplant_import_counter_mirror",
        "SELECT COUNT(*) AS n FROM smartplant_import_batches b WHERE "
        "b.rows_total <> b.rows_imported + b.rows_duplicate + b.rows_failed "
        "OR b.rows_imported <> (SELECT COUNT(*) FROM smartplant_readings r "
        "WHERE r.batch_id = b.id) "
        "OR b.rows_failed <> (SELECT COUNT(*) FROM smartplant_import_failures f "
        "WHERE f.batch_id = b.id) "
        "OR b.rows_out_of_order <> (SELECT COUNT(*) FROM smartplant_readings r "
        "WHERE r.batch_id = b.id AND r.late = 1) "
        "OR b.rows_out_of_order > b.rows_imported",
        "import counters mirror readings, failures and late rows exactly",
        "{n} import batch(es) whose counters do not mirror their rows",
    ),
    fail(
        "smartplant_readings",
        "smartplant_reading_plausible_range",
        "SELECT COUNT(*) AS n FROM smartplant_readings r "
        "JOIN smartplant_sensors s ON s.id = r.sensor_id WHERE "
        "r.value_milli < s.min_value_milli OR r.value_milli > s.max_value_milli "
        "OR r.quality NOT IN ('good', 'suspect') OR r.late NOT IN (0, 1)",
        "every reading sits inside its sensor's plausible range",
        "{n} reading(s) outside plausible range or with bad quality/late flags",
    ),
    fail(
        "smartplant_sensors",
        "smartplant_sensor_definition",
        "SELECT COUNT(*) AS n FROM smartplant_sensors WHERE "
        "min_value_milli >= max_value_milli OR calibration_gain_bps <= 0 "
        "OR sample_interval_seconds <= 0 OR unit <> CASE kind "
        "WHEN 'temperature_c' THEN 'deg_c' WHEN 'vibration_mm_s' THEN 'mm_s' "
        "WHEN 'pressure_kpa' THEN 'kpa' WHEN 'humidity_pct' THEN 'pct' "
        "WHEN 'current_a' THEN 'amp' WHEN 'flow_l_min' THEN 'l_min' "
        "WHEN 'ph' THEN 'ph' WHEN 'concentration_ppm' THEN 'ppm' "
        "WHEN 'run_hours' THEN 'hours' ELSE '' END",
        "sensor ranges, gain, interval and canonical unit are consistent",
        "{n} sensor(s) with an inconsistent definition",
    ),
    fail(
        "smartplant_calibrations",
        "smartplant_calibration_arithmetic",
        "SELECT COUNT(*) AS n FROM smartplant_calibrations WHERE "
        "drift_milli <> corrected_milli - reference_milli "
        "OR offset_after_milli <> offset_before_milli - drift_milli "
        "OR result <> CASE WHEN ABS(drift_milli) <= tolerance_milli "
        "THEN 'pass' ELSE 'fail' END",
        "calibration drift, offset shift and pass/fail chain exactly",
        "{n} calibration(s) whose arithmetic does not chain",
    ),
    fail(
        "smartplant_rollups",
        "smartplant_rollup_recompute",
        "SELECT COUNT(*) AS n FROM smartplant_rollups x WHERE "
        "x.sample_count <= 0 OR x.min_milli > x.mean_milli "
        "OR x.mean_milli > x.max_milli "
        "OR ABS(x.mean_milli * x.sample_count - x.sum_milli) * 2 > x.sample_count "
        "OR x.sample_count <> (SELECT COUNT(*) FROM smartplant_readings r "
        "WHERE r.sensor_id = x.sensor_id AND r.quality = 'good' AND "
        "(CASE x.bucket_kind WHEN 'hour' "
        "THEN substr(r.observed_at, 1, 13) || ':00:00' "
        "ELSE substr(r.observed_at, 1, 10) || 'T00:00:00' END) = x.bucket_start) "
        "OR x.sum_milli <> COALESCE((SELECT SUM(r.value_milli) "
        "FROM smartplant_readings r WHERE r.sensor_id = x.sensor_id "
        "AND r.quality = 'good' AND (CASE x.bucket_kind WHEN 'hour' "
        "THEN substr(r.observed_at, 1, 13) || ':00:00' "
        "ELSE substr(r.observed_at, 1, 10) || 'T00:00:00' END) = x.bucket_start), 0)",
        "rollups recompute exactly from the good readings in their bucket",
        "{n} rollup(s) that do not recompute from their readings",
    ),
    fail(
        "smartplant_alerts",
        "smartplant_alert_breach_and_stamps",
        "SELECT COUNT(*) AS n FROM smartplant_alerts a "
        "JOIN smartplant_alert_rules r ON r.id = a.rule_id WHERE "
        "(r.comparator = 'above' AND a.value_milli <= a.threshold_milli) "
        "OR (r.comparator = 'below' AND a.value_milli >= a.threshold_milli) "
        "OR (a.status = 'acknowledged' AND a.acknowledged_by = '') "
        "OR (a.status = 'resolved' AND (a.resolved_by = '' OR a.resolved_at = ''))",
        "alerts breached their threshold and carry their actor stamps",
        "{n} alert(s) that never breached or lack stamps",
    ),
    fail(
        "smartplant_work_orders",
        "smartplant_work_order_consistency",
        "SELECT COUNT(*) AS n FROM smartplant_work_orders w "
        "LEFT JOIN smartplant_maintenance_models mo ON mo.id = w.model_id WHERE "
        "(mo.id IS NOT NULL AND mo.machine_id <> w.machine_id) "
        "OR w.estimated_cost_cents < 0 OR w.actual_cost_cents < 0 "
        "OR (w.status = 'completed' AND (w.completed_by = '' OR w.completed_on = ''))",
        "work orders sit on their model's machine with sane costs and stamps",
        "{n} work order(s) inconsistent with their model or stamps",
    ),
    fail(
        "smartplant_assessments",
        "smartplant_assessment_bands",
        "SELECT COUNT(*) AS n FROM smartplant_assessments WHERE "
        "risk_band NOT IN ('ok', 'watch', 'due', 'overdue') OR sample_count <= 0",
        "assessments carry a known risk band from real samples",
        "{n} assessment(s) with an unknown band or no samples",
    ),
    fail(
        "smartplant_twin_links",
        "smartplant_twin_link_flow",
        "SELECT COUNT(*) AS n FROM smartplant_twin_links l "
        "JOIN smartplant_twin_nodes f ON f.id = l.from_node_id "
        "JOIN smartplant_twin_nodes t ON t.id = l.to_node_id WHERE "
        "t.sequence <= f.sequence OR f.plant_id <> t.plant_id "
        "OR l.plant_id <> f.plant_id OR l.share_bps <= 0 OR l.share_bps > 10000",
        "twin links run forward in sequence within one plant",
        "{n} twin link(s) running backwards or across plants",
    ),
    fail(
        "smartplant_twin_links",
        "smartplant_twin_link_shares",
        "SELECT COUNT(*) AS n FROM (SELECT from_node_id FROM smartplant_twin_links "
        "GROUP BY from_node_id HAVING SUM(share_bps) > 10000)",
        "flow shares out of a twin node never exceed the whole flow",
        "{n} twin node(s) whose outgoing shares exceed the flow",
    ),
    fail(
        "smartplant_twin_snapshots",
        "smartplant_snapshot_reconciliation",
        "SELECT COUNT(*) AS n FROM smartplant_twin_snapshots s WHERE "
        "s.wip_pieces <> COALESCE((SELECT SUM(queue_pieces) "
        "FROM smartplant_twin_snapshot_lines l WHERE l.snapshot_id = s.id), 0) "
        "OR s.throughput_pph <> MIN(s.demand_pieces_per_hour, s.effective_capacity_pph) "
        "OR s.shortfall_pph <> s.demand_pieces_per_hour - s.throughput_pph "
        "OR s.effective_capacity_pph <> COALESCE((SELECT MIN(capacity_pph) "
        "FROM smartplant_twin_snapshot_lines l WHERE l.snapshot_id = s.id "
        "AND l.capacity_pph > 0), 0)",
        "snapshots reconcile WIP, bottleneck capacity and throughput",
        "{n} twin snapshot(s) that do not reconcile with their lines",
    ),
    warn(
        "smartplant_sensors",
        "smartplant_sensors_degraded",
        "SELECT COUNT(*) AS n FROM smartplant_sensors WHERE status = 'degraded'",
        "no degraded sensors",
        "{n} degraded sensor(s) awaiting attention",
    ),
    warn(
        "smartplant_import_batches",
        "smartplant_imports_partial",
        "SELECT COUNT(*) AS n FROM smartplant_import_batches WHERE status IN ('partial', 'failed')",
        "no partial or failed telemetry imports",
        "{n} partial/failed import batch(es) with row failures to review",
    ),
    warn(
        "smartplant_alerts",
        "smartplant_alerts_critical_open",
        "SELECT COUNT(*) AS n FROM smartplant_alerts "
        "WHERE severity = 'critical' AND status IN ('open', 'acknowledged')",
        "no open critical alerts",
        "{n} open critical alert(s)",
    ),
)


def smartplant_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
