"""Data-platform tables. Composed into the snapshot spec (export v23).

Order is parents before children: definitions before schedules and
runs, rules before their runs and quarantine. ``scd_history`` has no
foreign keys (entity codes are deliberately not references, so
history survives the entity) and goes last.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "report_definitions": column_tuple(
        "id code name dataset definition owner status version created_at updated_at"
    ),
    "report_schedules": column_tuple(
        "id code definition_id cadence weekday day_of_month hour format recipients "
        "status last_run_at next_run_at created_at "
    ),
    "report_runs": column_tuple(
        "id code schedule_id definition_id ran_at rows format output_path status error duration_ms "
    ),
    "dq_rules": column_tuple("id code name kind table_name column_name params status created_at"),
    "dq_runs": column_tuple("id code rule_id ran_at checked violations status detail"),
    "dq_quarantine": column_tuple(
        "id run_id table_name row_id reason status created_at decided_by decided_at"
    ),
    "scd_history": column_tuple(
        "id entity_kind entity_code attribute old_value new_value effective_from "
        "effective_to changed_by source created_at "
    ),
}
