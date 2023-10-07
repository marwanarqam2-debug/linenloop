"""Doctor checks for simulation scenarios and runs."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, run_count_checks

_CHECKS: tuple[CountCheckSpec, ...] = (
    (
        "sim_scenarios",
        "sim_scenario_kinds",
        "SELECT COUNT(*) AS n FROM sim_scenarios WHERE kind NOT IN ('plant', "
        "'capacity', 'profitability', 'montecarlo') OR status NOT IN ('active', "
        "'archived') OR name = '' OR created_by = ''",
        "simulation scenarios carry a known kind and status",
        "{n} simulation scenario(s) with unknown kind/status or blanks",
        "fail",
    ),
    (
        "sim_scenarios",
        "sim_scenario_params_json",
        "SELECT COUNT(*) AS n FROM sim_scenarios WHERE NOT json_valid(params_json) OR "
        "json_type(params_json) <> 'object'",
        "scenario parameters are a JSON object",
        "{n} scenario(s) with malformed parameter JSON",
        "fail",
    ),
    (
        "sim_scenarios",
        "sim_scenario_plant",
        "SELECT COUNT(*) AS n FROM sim_scenarios WHERE kind IN ('plant', 'capacity') "
        "AND plant_id IS NULL",
        "plant and capacity scenarios name a plant",
        "{n} plant/capacity scenario(s) without a plant",
        "fail",
    ),
    (
        "sim_runs",
        "sim_run_status",
        "SELECT COUNT(*) AS n FROM sim_runs WHERE status NOT IN ('done', 'failed') OR "
        "actor = '' OR (status = 'done' AND finished_at IS NULL) OR (finished_at IS "
        "NOT NULL AND finished_at < started_at)",
        "simulation runs carry a known status and sane timestamps",
        "{n} simulation run(s) with bad status or timestamps",
        "fail",
    ),
    (
        "sim_runs",
        "sim_run_summary_json",
        "SELECT COUNT(*) AS n FROM sim_runs WHERE NOT json_valid(summary_json) OR "
        "json_type(summary_json) <> 'object' OR (status = 'failed'     AND "
        "json_extract(summary_json, '$.error') IS NULL)",
        "run summaries are JSON objects; failures name their error",
        "{n} run(s) with malformed summary JSON or unnamed failure",
        "fail",
    ),
    (
        "sim_runs",
        "sim_run_scenario",
        "SELECT COUNT(*) AS n FROM sim_runs r LEFT JOIN sim_scenarios s ON s.id = "
        "r.scenario_id WHERE s.id IS NULL",
        "every simulation run belongs to a scenario",
        "{n} orphan simulation run(s)",
        "fail",
    ),
)


def simulation_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
