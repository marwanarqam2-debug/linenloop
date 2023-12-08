"""Analytics tables. Composed into the snapshot spec.

Runs, cells, flags, points, scores and the experiment registry
travel with an export on purpose: restoring into a fresh database
should not erase the evidence behind a pricing or rollout decision.
Parents are declared before children so import satisfies the
foreign keys (``churn_scores`` also references ``customers``, and
``elasticity_runs`` references ``items`` -- both core tables,
already exported earlier).
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "cohort_runs": column_tuple(
        "id code granularity basis as_of max_age actor params summary created_at"
    ),
    "cohort_cells": column_tuple(
        "id run_id cohort_period age_periods customers_total customers_active "
        "retention_bps revenue_cents revenue_per_customer_cents "
    ),
    "anomaly_runs": column_tuple(
        "id code source metric method points_n flagged_n actor params summary created_at "
    ),
    "anomaly_flags": column_tuple("id run_id point_index point_label value score direction reason"),
    "elasticity_runs": column_tuple(
        "id code item_id source points_n elasticity intercept r_squared slope_se "
        "slope_t slope_p ci_low ci_high verdict actor params created_at "
    ),
    "elasticity_points": column_tuple("id run_id price_cents quantity"),
    "churn_model_runs": column_tuple(
        "id code target as_of seed train_n test_n positive_n features coefficients "
        "scaling metrics params actor created_at "
    ),
    "churn_scores": column_tuple("id run_id customer_id probability band explanation scored_at"),
    "experiments": column_tuple(
        "id code name hypothesis metric_kind primary_metric allocation_bps salt status "
        "decision decision_note actor created_at started_at ended_at "
    ),
    "experiment_assignments": column_tuple(
        "id experiment_id subject_code variant actor assigned_at"
    ),
    "experiment_observations": column_tuple(
        "id experiment_id subject_code variant value observed_on actor created_at"
    ),
}
