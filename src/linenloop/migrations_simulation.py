"""Schema migration v25: simulation scenarios and runs.

Engines are pure and in-memory; only the scenario definition and each
run's summary persist. Parameters and summaries are JSON text validated
against per-kind allowlists in :mod:`linenloop.sim_scenarios` before
they are stored, so the tables stay two coded entities instead of a
column per engine knob. The seed is stored on both scenario and run:
the scenario seed is the default, the run seed is what actually ran.
"""

from __future__ import annotations

SIMULATION_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        25,
        """
        CREATE TABLE sim_scenarios (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            kind TEXT NOT NULL,
            params_json TEXT NOT NULL DEFAULT '{}',
            seed INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_sim_scenarios_kind ON sim_scenarios(kind, status);
        CREATE INDEX idx_sim_scenarios_plant ON sim_scenarios(plant_id, status);
        CREATE TABLE sim_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            scenario_id INTEGER NOT NULL REFERENCES sim_scenarios(id),
            seed INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL DEFAULT 'done',
            summary_json TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL
        );
        CREATE INDEX idx_sim_runs_scenario ON sim_runs(scenario_id, id);
        CREATE INDEX idx_sim_runs_status ON sim_runs(status, finished_at);
        """,
    ),
)
