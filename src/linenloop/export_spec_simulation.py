"""Simulation tables. Composed into the snapshot spec (export v22)."""

from __future__ import annotations

TABLES: dict[str, tuple[str, ...]] = {
    "sim_scenarios": (
        "id",
        "code",
        "name",
        "plant_id",
        "kind",
        "params_json",
        "seed",
        "status",
        "created_by",
        "created_at",
    ),
    "sim_runs": (
        "id",
        "code",
        "scenario_id",
        "seed",
        "started_at",
        "finished_at",
        "status",
        "summary_json",
        "actor",
    ),
}
