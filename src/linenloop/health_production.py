"""Doctor checks for production engineering records.

Guards the invariants the domain maintains but an import or hand-edit
could break. Blocked compartments, open OEE events and missing
standards are warnings -- real plant states to clear, not corruption.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check

# (table guard, name, sql, ok, bad, status)
_CHECKS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "tunnel_washers",
        "tunnel_compartment_gaps",
        (
            "SELECT COUNT(*) AS n FROM tunnel_washers t WHERE EXISTS ("
            " SELECT 1 FROM tunnel_compartments c WHERE c.tunnel_id = t.id)"
            " AND (SELECT MAX(position) FROM tunnel_compartments WHERE tunnel_id = t.id)"
            " != (SELECT COUNT(*) FROM tunnel_compartments WHERE tunnel_id = t.id)"
        ),
        "tunnel compartment positions run without gaps",
        "{n} tunnel(s) with compartment position gaps",
        "fail",
    ),
    (
        "tunnel_washers",
        "tunnel_compartments_blocked",
        "SELECT COUNT(*) AS n FROM tunnel_compartments WHERE status = 'blocked'",
        "no tunnel compartment is blocked",
        "{n} tunnel compartment(s) blocked",
        "warn",
    ),
    (
        "tunnel_washers",
        "tunnel_run_batches_orphaned_position",
        (
            "SELECT COUNT(*) AS n FROM tunnel_run_batches b"
            " JOIN tunnel_runs r ON r.id = b.run_id"
            " WHERE b.status = 'in_tunnel' AND NOT EXISTS ("
            " SELECT 1 FROM tunnel_compartments c WHERE c.tunnel_id = r.tunnel_id"
            " AND c.position = b.compartment_position AND c.status = 'active')"
        ),
        "every in-tunnel batch sits in an active compartment",
        "{n} in-tunnel batch(es) in a missing or inactive compartment",
        "fail",
    ),
    (
        "sequence_plans",
        "sequence_plan_line_counts",
        (
            "SELECT COUNT(*) AS n FROM sequence_plans s WHERE s.job_count !="
            " (SELECT COUNT(*) FROM sequence_plan_lines WHERE plan_id = s.id)"
        ),
        "sequence plan line counts match their job counts",
        "{n} sequence plan(s) whose lines do not match the job count",
        "fail",
    ),
    (
        "sequence_plans",
        "sequence_plan_worse_than_fifo",
        (
            "SELECT COUNT(*) AS n FROM sequence_plans"
            " WHERE objective_minutes > fifo_objective_minutes"
        ),
        "no sequence plan is worse than its FIFO baseline",
        "{n} sequence plan(s) worse than FIFO",
        "fail",
    ),
    (
        "time_studies",
        "time_studies_finalised_without_standard",
        (
            "SELECT COUNT(*) AS n FROM time_studies WHERE status = 'finalised'"
            " AND standard_milli_minutes <= 0"
        ),
        "every finalised time study published a standard",
        "{n} finalised time study(ies) without a standard",
        "fail",
    ),
    (
        "time_studies",
        "labour_operations_without_standard",
        (
            "SELECT COUNT(*) AS n FROM labour_operations WHERE status = 'active'"
            " AND standard_milli_minutes <= 0"
        ),
        "every active labour operation has a standard",
        "{n} active labour operation(s) without a standard",
        "warn",
    ),
    (
        "line_balance_studies",
        "line_assignments_incomplete",
        (
            "SELECT COUNT(*) AS n FROM line_balance_studies s"
            " WHERE s.status IN ('balanced', 'finalised') AND"
            " (SELECT COUNT(*) FROM line_assignments WHERE study_id = s.id) !="
            " (SELECT COUNT(*) FROM line_tasks WHERE study_id = s.id)"
        ),
        "balanced studies assign every task exactly once",
        "{n} balanced study(ies) with incomplete assignments",
        "fail",
    ),
    (
        "oee_loss_categories",
        "oee_category_parents_missing",
        (
            "SELECT COUNT(*) AS n FROM oee_loss_categories c"
            " WHERE c.parent_code IS NOT NULL AND NOT EXISTS ("
            " SELECT 1 FROM oee_loss_categories p WHERE p.code = c.parent_code)"
        ),
        "every loss category parent exists",
        "{n} loss category(ies) with a missing parent",
        "fail",
    ),
    (
        "oee_events",
        "oee_events_open",
        "SELECT COUNT(*) AS n FROM oee_events WHERE ended_at IS NULL",
        "no OEE stop event is still open",
        "{n} OEE stop event(s) still open",
        "warn",
    ),
    (
        "oee_events",
        "oee_events_negative_minutes",
        "SELECT COUNT(*) AS n FROM oee_events WHERE minutes < 0",
        "no OEE event has negative minutes",
        "{n} OEE event(s) with negative minutes",
        "fail",
    ),
    (
        "oee_runs",
        "oee_runs_piece_counts",
        (
            "SELECT COUNT(*) AS n FROM oee_runs"
            " WHERE good_pieces + rewash_pieces + reject_pieces > total_pieces"
        ),
        "OEE piece counts never exceed their totals",
        "{n} OEE run(s) whose piece counts exceed the total",
        "fail",
    ),
)


def production_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "tunnel_washers" not in table_set:
        return checks
    for guard, name, sql, ok, bad, status in _CHECKS:
        if guard in table_set:
            count_check(db, checks, name, sql, ok, bad, status=status)
    return checks
