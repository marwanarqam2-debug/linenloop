"""Quality command groups: dq, scd and auditx.

Exit 1 follows the house negative-answer convention: a failing
quality rule, open quarantine, dormant actors, or audit findings.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import audit_analytics, data_quality, dq_reports, scd
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


# --- dq ------------------------------------------------------------------


def _rule_add(db: Database, a: Args) -> Result:
    params = c.json_object(a.params, "params") if a.params is not None else None
    return data_quality.create_rule(
        db, c.actor_from(a), a.code, a.name, a.kind, a.table, a.column, params
    ), 0


_rules_list = c.call_handler(data_quality.list_rules, "table", "status", "limit")


def _rule_run(db: Database, a: Args) -> Result:
    result = data_quality.run_rule(db, c.actor_from(a), a.code, a.as_of)
    return result, 0 if result["status"] == "pass" else 1


def _rules_run_all(db: Database, a: Args) -> Result:
    rows = data_quality.run_all(db, c.actor_from(a), a.as_of)
    return rows, 1 if any(row["status"] != "pass" for row in rows) else 0


def _quarantine(db: Database, a: Args) -> Result:
    rows = dq_reports.list_quarantine(db, a.status, a.table, a.limit)
    return rows, 1 if a.status == "open" and rows else 0


_quarantine_decide = c.call_handler(
    dq_reports.decide_quarantine, "quarantine_id", "status", actor=True
)


def _score(db: Database, a: Args) -> Result:
    rows = dq_reports.quality_score(db, a.table)
    return rows, 1 if any(int(row["violations"]) for row in rows) else 0


_seed = c.call_handler(dq_reports.seed_builtin_rules, actor=True)


def _register_dq(groups: SubParsers) -> None:
    g = c.add_group(groups, "dq", "data-quality rules, runs and quarantine")
    c.register_table(
        g,
        {
            "rule-add": (
                "add a data-quality rule",
                _rule_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--kind"),
                    req("--table"),
                    "--column",
                    "--params",
                ),
            ),
            "run": ("run one rule (exit 1 on fail/error)", _rule_run, ("code", "--as-of")),
            "run-all": (
                "run every active rule (exit 1 on any fail/error)",
                _rules_run_all,
                ("--as-of",),
            ),
            "quarantine": (
                "list quarantined rows (exit 1 while open rows remain)",
                _quarantine,
                (dft("--status", "open"), "--table", LIMIT),
            ),
            "decide": (
                "accept or mark fixed a quarantine entry",
                _quarantine_decide,
                (("quarantine_id", {"type": int}), req("--status")),
            ),
            "score": (
                "quality score in bps per table (exit 1 on violations)",
                _score,
                ("--table",),
            ),
            "seed": ("seed built-in rules for core tables", _seed, ()),
        },
    )
    c.list_leaf(g, "list data-quality rules", _rules_list, "--table", "--status")
    c.code_leaf(g, "rule-retire", "retire a data-quality rule", data_quality.retire_rule)


# --- scd -----------------------------------------------------------------


_capture = c.call_handler(
    scd.capture_snapshot,
    "kind",
    actor=True,
    kw={"effective_on": "effective_on", "source": "source"},
)


_as_of = c.call_handler(
    scd.value_as_of, "kind", "code", "attribute", "on", negative_unless_key="found"
)


_history = c.call_handler(scd.history_for, "kind", "code", "attribute", "limit")


_changes = c.call_handler(scd.changes, "period_start", "period_end", "kind")


_reconstruct = c.call_handler(scd.reconstruct, "kind", "code", "on", negative_unless_key="complete")


def _register_scd(groups: SubParsers) -> None:
    g = c.add_group(groups, "scd", "slowly-changing dimension history")
    c.register_table(
        g,
        {
            "capture": (
                "snapshot tracked attributes into history",
                _capture,
                (dft("--kind", "all"), "--effective-on", dft("--source", "snapshot")),
            ),
            "as-of": (
                "tracked value in force on a date (exit 1 when unknown)",
                _as_of,
                (req("--kind"), req("--code"), req("--attribute"), req("--on")),
            ),
            "history": (
                "attribute history for one entity",
                _history,
                (req("--kind"), req("--code"), "--attribute", LIMIT),
            ),
            "changes": ("intervals beginning in a period", _changes, (*PERIOD, "--kind")),
            "reconstruct": (
                "all tracked attributes as of a date (exit 1 when partial)",
                _reconstruct,
                (req("--kind"), req("--code"), req("--on")),
            ),
        },
    )


# --- auditx --------------------------------------------------------------


_activity = c.call_handler(audit_analytics.activity, "period_start", "period_end", "group_by")


_volume = c.call_handler(audit_analytics.volume, "period_start", "period_end", "granularity")


def _actors(db: Database, a: Args) -> Result:
    rows = audit_analytics.actors(db, a.as_of, a.dormant_days, a.limit)
    return rows, 1 if any(row["dormant"] for row in rows) else 0


_unusual = c.call_handler(
    audit_analytics.unusual,
    "period_start",
    "period_end",
    "burst_threshold",
    negative_key="findings",
)


_timeline = c.call_handler(audit_analytics.entity_timeline, "entity", "entity_id", "limit")


def _register_auditx(groups: SubParsers) -> None:
    g = c.add_group(groups, "auditx", "audit-log analytics")
    c.register_table(
        g,
        {
            "activity": (
                "volume by actor, action or entity",
                _activity,
                (*PERIOD, dft("--group-by", "actor")),
            ),
            "volume": (
                "daily or hourly volume, zero-filled",
                _volume,
                (*PERIOD, dft("--granularity", "daily")),
            ),
            "actors": (
                "first/last seen and dormancy (exit 1 when any dormant)",
                _actors,
                ("--as-of", int_arg("--dormant-days", 90), LIMIT),
            ),
            "unusual": (
                "off-hours, bursts and volume outliers (exit 1 on findings)",
                _unusual,
                (*PERIOD, int_arg("--burst-threshold", 20)),
            ),
            "timeline": (
                "chronological entries for one entity",
                _timeline,
                (req("--entity"), ("--entity-id", {"type": int}), LIMIT),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_dq(groups)
    _register_scd(groups)
    _register_auditx(groups)
