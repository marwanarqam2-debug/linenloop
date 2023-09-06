"""Analytics command groups: cohort, anomaly, elasticity, predict, experiment.

Exit-1 negatives, by group: cohort retention below the floor;
anomaly scans/flags that found anomalies; elasticity estimates that
are not significant at 5%; prediction scores containing a high-risk
customer; experiment analyses that are not significant. Everything
else that answers exits 0; unusable input exits 2 via the domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import anomalies, cohorts, elasticity
from linenloop.cli import analytics_ops
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG


def _float_arg(name: str, default: float) -> c.ArgSpec:
    return (name, {"type": float, "default": default})


# --- cohort ---------------------------------------------------------------


def _cohort_run(db: Database, a: Args) -> Result:
    return cohorts.run_cohort(
        db, c.actor_from(a), a.code, a.granularity, a.basis, a.as_of, a.max_age
    ), 0


def _cohort_retention(db: Database, a: Args) -> Result:
    rows = cohorts.retention_below(db, a.code, a.floor_percent)
    return rows, 1 if rows else 0


def _register_cohort(groups: SubParsers) -> None:
    g = c.add_group(groups, "cohort", "customer cohort retention and revenue")
    c.register_table(
        g,
        {
            "run": (
                "compute and persist a cohort matrix",
                _cohort_run,
                (
                    req("--code"),
                    dft("--granularity", "month"),
                    dft("--basis", "first_contract"),
                    "--as-of",
                    int_arg("--max-age", 24),
                ),
            ),
            "show": (
                "show one cohort run",
                lambda db, a: (cohorts.get_cohort_run(db, a.code), 0),
                ("code",),
            ),
            "matrix": (
                "persisted retention/revenue matrix for a run",
                lambda db, a: (cohorts.cohort_matrix(db, a.code), 0),
                ("code",),
            ),
            "curve": (
                "one cohort's retention curve",
                lambda db, a: (cohorts.cohort_curve(db, a.code, a.cohort), 0),
                ("code", req("--cohort")),
            ),
            "retention": (
                "cohorts below a retention floor (exit 1 when any)",
                _cohort_retention,
                ("code", _float_arg("--floor-percent", 50.0)),
            ),
        },
    )
    c.list_leaf(g, "list cohort runs", lambda db, a: (cohorts.list_cohort_runs(db, a.limit), 0))


# --- anomaly --------------------------------------------------------------


def _anomaly_scan(db: Database, a: Args) -> Result:
    params: dict[str, float] = {
        "threshold": a.threshold,
        "fence_k": a.fence_k,
        "lam": a.lam,
        "width": a.width,
    }
    if a.points:
        result = anomalies.scan_supplied(db, c.actor_from(a), a.code, a.points, a.method, **params)
    elif a.source:
        if not a.period_start or not a.period_end:
            raise ValidationError("extracted series need --period-start and --period-end")
        result = anomalies.scan_extracted(
            db,
            c.actor_from(a),
            a.code,
            a.source,
            a.metric,
            a.period_start,
            a.period_end,
            a.meter,
            a.method,
            **params,
        )
    else:
        raise ValidationError("supply --points or --source with a period")
    return result, 1 if int(result["flagged_n"]) else 0


def _anomaly_flags(db: Database, a: Args) -> Result:
    rows = anomalies.anomaly_flags(db, a.code)
    return rows, 1 if rows else 0


def _register_anomaly(groups: SubParsers) -> None:
    g = c.add_group(groups, "anomaly", "robust anomaly detection on operational series")
    c.register_table(
        g,
        {
            "scan": (
                "scan supplied points or an extracted series (exit 1 on flags)",
                _anomaly_scan,
                (
                    "--code",
                    "--points",
                    "--source",
                    dft("--metric", "count"),
                    "--period-start",
                    "--period-end",
                    "--meter",
                    dft("--method", "all"),
                    _float_arg("--threshold", 3.5),
                    _float_arg("--fence-k", 1.5),
                    _float_arg("--lam", 0.3),
                    _float_arg("--width", 3.0),
                ),
            ),
            "show": (
                "show one anomaly run",
                lambda db, a: (anomalies.get_anomaly_run(db, a.code), 0),
                ("code",),
            ),
            "flags": (
                "flagged points of a run (exit 1 when any)",
                _anomaly_flags,
                ("code",),
            ),
        },
    )
    c.list_leaf(g, "list anomaly runs", lambda db, a: (anomalies.list_anomaly_runs(db, a.limit), 0))


# --- elasticity -----------------------------------------------------------


def _elasticity_estimate(db: Database, a: Args) -> Result:
    if bool(a.points) == bool(a.item):
        raise ValidationError("supply exactly one of --points or --item")
    if a.points:
        result = elasticity.estimate_supplied(db, c.actor_from(a), a.code, a.points, a.confidence)
    else:
        result = elasticity.estimate_for_item(
            db,
            c.actor_from(a),
            a.code,
            a.item,
            a.period_start,
            a.period_end,
            a.confidence,
        )
    return result, 0 if result["significant"] else 1


def _elasticity_scenarios(db: Database, a: Args) -> Result:
    try:
        prices = [int(part.strip()) for part in a.prices.split(",") if part.strip()]
    except ValueError:
        raise ValidationError(f"prices are comma-separated cents: {a.prices!r}") from None
    return elasticity.price_scenarios(db, a.code, prices), 0


def _register_elasticity(groups: SubParsers) -> None:
    g = c.add_group(groups, "elasticity", "price elasticity from log-log regression")
    c.register_table(
        g,
        {
            "estimate": (
                "estimate elasticity (exit 1 when not significant)",
                _elasticity_estimate,
                (
                    "--code",
                    "--points",
                    "--item",
                    "--period-start",
                    "--period-end",
                    _float_arg("--confidence", 0.95),
                ),
            ),
            "show": (
                "show one elasticity run",
                lambda db, a: (elasticity.get_elasticity_run(db, a.code), 0),
                ("code",),
            ),
            "scenarios": (
                "predicted quantity/revenue at candidate prices",
                _elasticity_scenarios,
                ("code", req("--prices")),
            ),
        },
    )
    c.list_leaf(
        g,
        "list elasticity runs",
        lambda db, a: (elasticity.list_elasticity_runs(db, a.limit), 0),
    )


def register(groups: SubParsers) -> None:
    _register_cohort(groups)
    _register_anomaly(groups)
    _register_elasticity(groups)
    analytics_ops.register(groups)
