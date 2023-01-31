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


def _rules_list(db: Database, a: Args) -> Result:
    return data_quality.list_rules(db, a.table, a.status, a.limit), 0


def _rule_run(db: Database, a: Args) -> Result:
    result = data_quality.run_rule(db, c.actor_from(a), a.code, a.as_of)
    return result, 0 if result["status"] == "pass" else 1


def _rules_run_all(db: Database, a: Args) -> Result:
    rows = data_quality.run_all(db, c.actor_from(a), a.as_of)
    return rows, 1 if any(row["status"] != "pass" for row in rows) else 0


def _quarantine(db: Database, a: Args) -> Result:
    rows = dq_reports.list_quarantine(db, a.status, a.table, a.limit)
    return rows, 1 if a.status == "open" and rows else 0


def _quarantine_decide(db: Database, a: Args) -> Result:
    return dq_reports.decide_quarantine(db, c.actor_from(a), a.quarantine_id, a.status), 0


def _score(db: Database, a: Args) -> Result:
    rows = dq_reports.quality_score(db, a.table)
    return rows, 1 if any(int(row["violations"]) for row in rows) else 0


def _seed(db: Database, a: Args) -> Result:
    return dq_reports.seed_builtin_rules(db, c.actor_from(a)), 0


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


def _capture(db: Database, a: Args) -> Result:
    return scd.capture_snapshot(
        db, c.actor_from(a), a.kind, effective_on=a.effective_on, source=a.source
    ), 0


def _as_of(db: Database, a: Args) -> Result:
    result = scd.value_as_of(db, a.kind, a.code, a.attribute, a.on)
    return result, 0 if result["found"] else 1


def _history(db: Database, a: Args) -> Result:
    return scd.history_for(db, a.kind, a.code, a.attribute, a.limit), 0


def _changes(db: Database, a: Args) -> Result:
    return scd.changes(db, a.period_start, a.period_end, a.kind), 0


def _reconstruct(db: Database, a: Args) -> Result:
    result = scd.reconstruct(db, a.kind, a.code, a.on)
    return result, 0 if result["complete"] else 1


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


def _activity(db: Database, a: Args) -> Result:
    return audit_analytics.activity(db, a.period_start, a.period_end, a.group_by), 0


def _volume(db: Database, a: Args) -> Result:
    return audit_analytics.volume(db, a.period_start, a.period_end, a.granularity), 0


def _actors(db: Database, a: Args) -> Result:
    rows = audit_analytics.actors(db, a.as_of, a.dormant_days, a.limit)
    return rows, 1 if any(row["dormant"] for row in rows) else 0


def _unusual(db: Database, a: Args) -> Result:
    result = audit_analytics.unusual(db, a.period_start, a.period_end, a.burst_threshold)
    return result, 1 if result["findings"] else 0


def _timeline(db: Database, a: Args) -> Result:
    return audit_analytics.entity_timeline(db, a.entity, a.entity_id, a.limit), 0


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
