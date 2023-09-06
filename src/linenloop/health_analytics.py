"""Doctor checks for analytics: persisted analysis stays coherent.

The invariants are the ones the domain modules enforce on write --
cells that cannot exceed their cohort, probabilities inside [0, 1],
observations that agree with their assignment, decided experiments
that carry a decision. A running experiment with no observations is
a warning, not a failure: it may simply have started today.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def analytics_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "cohort_cells" in table_set:
        count_check(
            db,
            checks,
            "cohort_cells_active_exceeds_total",
            "SELECT COUNT(*) AS n FROM cohort_cells"
            " WHERE customers_active > customers_total OR retention_bps NOT BETWEEN 0 AND 10000",
            "every cohort cell retains at most its whole cohort",
            "{n} cohort cell(s) with active customers above the cohort size",
        )
    if "churn_scores" in table_set:
        count_check(
            db,
            checks,
            "churn_scores_probability_range",
            "SELECT COUNT(*) AS n FROM churn_scores WHERE probability < 0 OR probability > 1",
            "every churn score is a probability in [0, 1]",
            "{n} churn score(s) outside [0, 1]",
        )
    if "elasticity_runs" in table_set:
        count_check(
            db,
            checks,
            "elasticity_runs_thin",
            "SELECT COUNT(*) AS n FROM elasticity_runs WHERE points_n < 3",
            "every elasticity fit rests on at least three points",
            "{n} elasticity run(s) fitted on fewer than three points",
        )
    if "experiments" in table_set:
        count_check(
            db,
            checks,
            "experiments_decided_without_decision",
            "SELECT COUNT(*) AS n FROM experiments WHERE status = 'decided' AND decision = ''",
            "every decided experiment records its decision",
            "{n} decided experiment(s) without a recorded decision",
        )
        count_check(
            db,
            checks,
            "experiments_running_without_observations",
            "SELECT COUNT(*) AS n FROM experiments e WHERE e.status = 'running'"
            " AND NOT EXISTS (SELECT 1 FROM experiment_observations o"
            " WHERE o.experiment_id = e.id)",
            "every running experiment has observations",
            "{n} running experiment(s) with no observations yet",
            status="warn",
        )
    if "experiment_observations" in table_set:
        count_check(
            db,
            checks,
            "experiment_observations_variant_mismatch",
            "SELECT COUNT(*) AS n FROM experiment_observations o"
            " JOIN experiment_assignments a"
            " ON a.experiment_id = o.experiment_id AND a.subject_code = o.subject_code"
            " WHERE a.variant != o.variant",
            "every observation agrees with its subject's assignment",
            "{n} observation(s) recorded against the wrong variant",
        )
    return checks
