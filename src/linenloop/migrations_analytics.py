"""Schema migration v34: analytics and ML-lite bookkeeping.

Analysis that is not persisted gets re-run with different parameters
until it agrees with the room. So every cohort matrix, anomaly scan,
elasticity fit and churn model is a coded run row carrying its
parameters, actor and headline results, with the detail (cells,
flags, points, scores) in child tables. Experiments are a registry
with deterministic assignments and observations, so a decision can
be re-derived from records rather than memory. Probabilities and
fitted coefficients are REAL; money stays integer USD cents.
"""

from __future__ import annotations

ANALYTICS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        34,
        """
        CREATE TABLE cohort_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            granularity TEXT NOT NULL,
            basis TEXT NOT NULL,
            as_of TEXT NOT NULL,
            max_age INTEGER NOT NULL,
            actor TEXT NOT NULL,
            params TEXT NOT NULL DEFAULT '{}',
            summary TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE TABLE cohort_cells (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES cohort_runs(id),
            cohort_period TEXT NOT NULL,
            age_periods INTEGER NOT NULL,
            customers_total INTEGER NOT NULL,
            customers_active INTEGER NOT NULL,
            retention_bps INTEGER NOT NULL,
            revenue_cents INTEGER NOT NULL DEFAULT 0,
            revenue_per_customer_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, cohort_period, age_periods)
        );
        CREATE INDEX idx_cohort_cells_run ON cohort_cells(run_id, cohort_period, age_periods);
        CREATE TABLE anomaly_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL,
            metric TEXT NOT NULL,
            method TEXT NOT NULL,
            points_n INTEGER NOT NULL,
            flagged_n INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            params TEXT NOT NULL DEFAULT '{}',
            summary TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE TABLE anomaly_flags (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES anomaly_runs(id),
            point_index INTEGER NOT NULL,
            point_label TEXT NOT NULL,
            value REAL NOT NULL,
            score REAL NOT NULL,
            direction TEXT NOT NULL,
            reason TEXT NOT NULL,
            UNIQUE (run_id, point_index, reason)
        );
        CREATE INDEX idx_anomaly_flags_run ON anomaly_flags(run_id, point_index);
        CREATE TABLE elasticity_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            item_id INTEGER REFERENCES items(id),
            source TEXT NOT NULL,
            points_n INTEGER NOT NULL,
            elasticity REAL NOT NULL,
            intercept REAL NOT NULL,
            r_squared REAL NOT NULL,
            slope_se REAL NOT NULL,
            slope_t REAL NOT NULL,
            slope_p REAL NOT NULL,
            ci_low REAL NOT NULL,
            ci_high REAL NOT NULL,
            verdict TEXT NOT NULL,
            actor TEXT NOT NULL,
            params TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE TABLE elasticity_points (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES elasticity_runs(id),
            price_cents INTEGER NOT NULL,
            quantity INTEGER NOT NULL
        );
        CREATE INDEX idx_elasticity_points_run ON elasticity_points(run_id);
        CREATE TABLE churn_model_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            target TEXT NOT NULL,
            as_of TEXT NOT NULL,
            seed INTEGER NOT NULL,
            train_n INTEGER NOT NULL,
            test_n INTEGER NOT NULL,
            positive_n INTEGER NOT NULL,
            features TEXT NOT NULL DEFAULT '[]',
            coefficients TEXT NOT NULL DEFAULT '{}',
            scaling TEXT NOT NULL DEFAULT '{}',
            metrics TEXT NOT NULL DEFAULT '{}',
            params TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE churn_scores (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES churn_model_runs(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            probability REAL NOT NULL,
            band TEXT NOT NULL,
            explanation TEXT NOT NULL DEFAULT '{}',
            scored_at TEXT NOT NULL,
            UNIQUE (run_id, customer_id)
        );
        CREATE INDEX idx_churn_scores_run ON churn_scores(run_id, probability);
        CREATE INDEX idx_churn_scores_customer ON churn_scores(customer_id);
        CREATE INDEX idx_elasticity_runs_item ON elasticity_runs(item_id);
        CREATE TABLE experiments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            hypothesis TEXT NOT NULL DEFAULT '',
            metric_kind TEXT NOT NULL,
            primary_metric TEXT NOT NULL,
            allocation_bps INTEGER NOT NULL DEFAULT 5000,
            salt TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            decision TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT,
            ended_at TEXT
        );
        CREATE TABLE experiment_assignments (
            id INTEGER PRIMARY KEY,
            experiment_id INTEGER NOT NULL REFERENCES experiments(id),
            subject_code TEXT NOT NULL,
            variant TEXT NOT NULL,
            actor TEXT NOT NULL,
            assigned_at TEXT NOT NULL,
            UNIQUE (experiment_id, subject_code)
        );
        CREATE INDEX idx_experiment_assignments_exp
            ON experiment_assignments(experiment_id, variant);
        CREATE TABLE experiment_observations (
            id INTEGER PRIMARY KEY,
            experiment_id INTEGER NOT NULL REFERENCES experiments(id),
            subject_code TEXT NOT NULL,
            variant TEXT NOT NULL,
            value REAL NOT NULL,
            observed_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_experiment_observations_exp
            ON experiment_observations(experiment_id, variant, observed_on);
        """,
    ),
)
