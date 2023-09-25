"""Customer health-score and churn command groups."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import churn, churn_reports, health_history, health_scores
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG
PERIOD = c.PERIOD_ARGS


def _config_add(db: Database, a: Args) -> Result:
    return health_scores.add_config(
        db, c.actor_from(a), a.code, a.name, a.otif, a.complaints, a.payment, a.usage, a.engagement
    ), 0


def _explain(db: Database, a: Args) -> Result:
    result = health_scores.explain_health(
        db, a.customer, a.period_start, a.period_end, a.contract, a.config
    )
    return result, 1 if int(result["score"]) < 55 else 0


def _snapshot(db: Database, a: Args) -> Result:
    row = health_history.snapshot_health(
        db, c.actor_from(a), a.code, a.customer, a.period_start, a.period_end, a.contract, a.config
    )
    return row, 1 if int(row["score"]) < 55 else 0


def _trend(db: Database, a: Args) -> Result:
    result = health_history.health_trend(db, a.customer, a.contract, a.limit)
    return result, 1 if result["direction"] == "declining" else 0


def _register_health(groups: SubParsers) -> None:
    g = c.add_group(groups, "health-score", "contract health scores, snapshots and trend")
    c.register_table(
        g,
        {
            "config-add": (
                "add a weighted health config (bps, sums to 10000)",
                _config_add,
                (
                    req("--code"),
                    req("--name"),
                    int_arg("--otif"),
                    int_arg("--complaints"),
                    int_arg("--payment"),
                    int_arg("--usage"),
                    int_arg("--engagement"),
                ),
            ),
            "config-show": (
                "show a health config",
                lambda db, a: (health_scores.get_config(db, a.code), 0),
                ("code",),
            ),
            "config-list": (
                "list health configs",
                lambda db, a: (health_scores.list_configs(db, a.status, a.limit), 0),
                ("--status", LIMIT),
            ),
            "config-retire": (
                "retire a health config",
                c.code_handler(health_scores.retire_config),
                ("code",),
            ),
            "explain": (
                "live score with components and facts (exit 1 below watch)",
                _explain,
                (req("--customer"), "--period-start", "--period-end", "--contract", "--config"),
            ),
            "snapshot": (
                "freeze a health snapshot (exit 1 below watch)",
                _snapshot,
                (req("--code"), req("--customer"), *PERIOD, "--contract", "--config"),
            ),
            "show": (
                "show a health snapshot",
                lambda db, a: (health_history.get_snapshot(db, a.code), 0),
                ("code",),
            ),
            "list": (
                "list health snapshots",
                lambda db, a: (health_history.list_snapshots(db, a.customer, a.band, a.limit), 0),
                ("--customer", "--band", LIMIT),
            ),
            "trend": (
                "snapshot trend for a customer (exit 1 when declining)",
                _trend,
                (req("--customer"), "--contract", int_arg("--limit", 12)),
            ),
            "fleet": (
                "latest snapshot per customer, worst first",
                _fleet,
                ("--band", flag("--below-watch")),
            ),
        },
    )


def _churn_assess(db: Database, a: Args) -> Result:
    if a.code:
        row = churn.assess_churn(db, c.actor_from(a), a.code, a.customer, a.as_of)
        return row, 1 if row["band"] in ("high", "critical") else 0
    result = churn.assess_live(db, a.customer, a.as_of)
    return result, 1 if result["band"] in ("high", "critical") else 0


def _movement(db: Database, a: Args) -> Result:
    rows = churn_reports.risk_movement(db, a.customer)
    return rows, 1 if any((row["delta"] or 0) > 0 for row in rows) else 0


def _fleet(db: Database, a: Args) -> Result:
    rows = health_history.fleet_health(db, a.band)
    if a.below_watch:
        rows = [row for row in rows if int(row["score"]) < 55]
        return rows, 1 if rows else 0
    return rows, 0


def _assess_all(db: Database, a: Args) -> Result:
    result = churn_reports.assess_all(db, c.actor_from(a), a.code_prefix, a.as_of)
    return result, 1 if result["high_or_critical"] else 0


def _register_churn(groups: SubParsers) -> None:
    g = c.add_group(groups, "churn", "rule-based churn risk, watchlist and movement")
    c.register_table(
        g,
        {
            "rules": (
                "the published churn rule table",
                lambda db, a: (churn.rule_catalogue(), 0),
                (),
            ),
            "assess": (
                "assess a customer; --code stores it (exit 1 high/critical)",
                _churn_assess,
                (req("--customer"), "--code", "--as-of"),
            ),
            "show": (
                "show a stored churn assessment",
                lambda db, a: (churn.get_assessment(db, a.code), 0),
                ("code",),
            ),
            "list": (
                "list churn assessments",
                lambda db, a: (churn.list_assessments(db, a.customer, a.band, a.limit), 0),
                ("--customer", "--band", LIMIT),
            ),
            "watchlist": (
                "latest assessment per customer at/above a band (exit 1 when any)",
                lambda db, a: c.negative(churn_reports.watchlist(db, a.min_band)),
                (dft("--min-band", "medium"),),
            ),
            "assess-all": (
                "assess every customer, storing each (exit 1 on high/critical)",
                _assess_all,
                (req("--code-prefix"), "--as-of"),
            ),
            "movement": (
                "risk movement since the previous assessment (exit 1 on risers)",
                _movement,
                ("--customer",),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_health(groups)
    _register_churn(groups)
