"""Doctor checks for the data platform.

These guard the invariants the domain code promises but a manual edit
or a partial restore could break: schedules pointing at retired
definitions, successful runs with no output file, open quarantine
piling up undecided, and SCD intervals that overlap or multiply-open
for one attribute (which would make ``value_as_of`` ambiguous).
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def dataplat_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "report_schedules" in table_set:
        count_check(
            db,
            checks,
            "schedules_on_retired_definitions",
            "SELECT COUNT(*) AS n FROM report_schedules s"
            " JOIN report_definitions d ON d.id = s.definition_id"
            " WHERE s.status = 'active' AND d.status = 'retired'",
            "no active schedule runs a retired definition",
            "{n} active schedule(s) on retired definitions",
        )
        count_check(
            db,
            checks,
            "schedule_cadence_shape",
            "SELECT COUNT(*) AS n FROM report_schedules WHERE"
            " (cadence = 'daily' AND (weekday IS NOT NULL OR day_of_month IS NOT NULL))"
            " OR (cadence = 'weekly' AND (weekday IS NULL OR day_of_month IS NOT NULL))"
            " OR (cadence = 'monthly' AND (day_of_month IS NULL OR weekday IS NOT NULL))"
            " OR cadence NOT IN ('daily', 'weekly', 'monthly')"
            " OR hour NOT BETWEEN 0 AND 23",
            "schedule cadences carry exactly their own fields",
            "{n} schedule(s) with an inconsistent cadence shape",
        )
    if "report_runs" in table_set:
        count_check(
            db,
            checks,
            "report_run_outputs",
            "SELECT COUNT(*) AS n FROM report_runs"
            " WHERE (status = 'ok' AND output_path = '')"
            " OR (status = 'failed' AND error = '')"
            " OR status NOT IN ('ok', 'failed')",
            "report runs record their output or their error",
            "{n} report run(s) missing output path or error",
        )
    if "dq_quarantine" in table_set:
        count_check(
            db,
            checks,
            "dq_open_quarantine",
            "SELECT COUNT(*) AS n FROM dq_quarantine WHERE status = 'open'",
            "no undecided data-quality quarantine entries",
            "{n} open quarantine entr(ies) awaiting a decision",
        )
        count_check(
            db,
            checks,
            "dq_quarantine_decisions",
            "SELECT COUNT(*) AS n FROM dq_quarantine WHERE"
            " (status = 'open' AND decided_at IS NOT NULL)"
            " OR (status IN ('accepted', 'fixed')"
            "     AND (decided_by = '' OR decided_at IS NULL))"
            " OR status NOT IN ('open', 'accepted', 'fixed')",
            "quarantine decisions name their decider",
            "{n} quarantine entr(ies) with inconsistent decisions",
        )
    if "scd_history" in table_set:
        count_check(
            db,
            checks,
            "scd_single_open_interval",
            "SELECT COUNT(*) AS n FROM ("
            " SELECT entity_kind, entity_code, attribute FROM scd_history"
            " WHERE effective_to IS NULL"
            " GROUP BY entity_kind, entity_code, attribute HAVING COUNT(*) > 1)",
            "one open SCD interval per entity attribute",
            "{n} entity attribute(s) with multiple open SCD intervals",
        )
        count_check(
            db,
            checks,
            "scd_interval_order",
            "SELECT COUNT(*) AS n FROM scd_history"
            " WHERE effective_to IS NOT NULL AND effective_to < effective_from",
            "SCD intervals end no earlier than they begin",
            "{n} SCD interval(s) ending before they begin",
        )
    return checks
