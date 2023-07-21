"""Customer-success command groups.

Groups: ``onboard`` (templates, plans, readiness), ``health-score``
(configs, explain, snapshots, trend), ``churn`` (rules, assess,
watchlist, movement), ``whitespace`` (gaps, matrix, opportunities),
``qbr`` (preview, generate, packs) and ``reference`` (consent,
eligibility, visits, fatigue). Exit 1 is the negative answer:
not-ready gates and overdue tasks, health below watch, high or
critical churn, whitespace found, ineligible or fatigued references.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import churn, health_history, health_scores, onboarding, onboarding_plans
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG
PERIOD = c.PERIOD_ARGS


def _owners(text: str | None) -> dict[str, str]:
    owners: dict[str, str] = {}
    if not text:
        return owners
    for part in text.split(","):
        role, sep, owner = part.partition("=")
        if not sep or not role.strip() or not owner.strip():
            raise ValidationError(f"--owners entries look like role=name: {part!r}")
        if role.strip() in owners:
            raise ValidationError(f"--owners names role {role.strip()} twice")
        owners[role.strip()] = owner.strip()
    return owners


# --- onboard ---------------------------------------------------------------


def _template_add(db: Database, a: Args) -> Result:
    return onboarding.add_template(db, c.actor_from(a), a.code, a.name, a.kind or ""), 0


def _template_task(db: Database, a: Args) -> Result:
    return onboarding.add_template_task(
        db,
        c.actor_from(a),
        a.template,
        a.seq,
        a.title,
        a.owner_role,
        a.due_offset_days,
        required=not a.optional,
        gate=a.gate,
    ), 0


def _plan_start(db: Database, a: Args) -> Result:
    return onboarding_plans.instantiate_plan(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.starts,
        template_code=a.template,
        contract_code=a.contract,
        target_go_live_on=a.go_live,
        owners=_owners(a.owners),
    ), 0


def _task_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return onboarding_plans.set_task_status(
            db, c.actor_from(a), a.plan, a.seq, status, a.note or "", a.on
        ), 0

    return handle


def _readiness(db: Database, a: Args) -> Result:
    result = onboarding_plans.readiness(db, a.plan, a.as_of)
    return result, 0 if result["ready"] else 1


def _plan_summary(db: Database, a: Args) -> Result:
    result = onboarding_plans.plan_summary(db, a.as_of)
    return result, 1 if result["overdue_gate_tasks"] else 0


def _register_onboard(groups: SubParsers) -> None:
    g = c.add_group(groups, "onboard", "onboarding templates, plans and go-live gates")
    c.register_table(
        g,
        {
            "template-add": (
                "add an onboarding template",
                _template_add,
                (req("--code"), req("--name"), "--kind"),
            ),
            "template-show": (
                "show a template and its tasks",
                lambda db, a: (onboarding.get_template(db, a.code), 0),
                ("code",),
            ),
            "template-list": (
                "list templates",
                lambda db, a: (onboarding.list_templates(db, a.status, a.kind, a.limit), 0),
                ("--status", "--kind", LIMIT),
            ),
            "template-retire": (
                "retire a template",
                c.status_handler(onboarding.set_template_status, "retired"),
                ("code",),
            ),
            "template-activate": (
                "reactivate a template",
                c.status_handler(onboarding.set_template_status, "active"),
                ("code",),
            ),
            "task-add": (
                "add a task to a template",
                _template_task,
                (
                    req("--template"),
                    int_arg("--seq"),
                    req("--title"),
                    dft("--owner-role", "success"),
                    int_arg("--due-offset-days", 0),
                    flag("--optional"),
                    flag("--gate"),
                ),
            ),
            "task-remove": (
                "remove a template task",
                lambda db, a: (
                    onboarding.remove_template_task(db, c.actor_from(a), a.template, a.seq),
                    0,
                ),
                (req("--template"), int_arg("--seq")),
            ),
            "plan-start": (
                "instantiate a plan for a customer",
                _plan_start,
                (
                    req("--code"),
                    req("--customer"),
                    req("--starts"),
                    "--template",
                    "--contract",
                    "--go-live",
                    "--owners",
                ),
            ),
            "plan-show": (
                "show a plan, tasks and progress",
                lambda db, a: (onboarding_plans.get_plan(db, a.code), 0),
                ("code",),
            ),
            "plan-list": (
                "list plans",
                lambda db, a: (onboarding_plans.list_plans(db, a.customer, a.status, a.limit), 0),
                ("--customer", "--status", LIMIT),
            ),
            "task-done": (
                "mark a plan task done",
                _task_status("done"),
                (req("--plan"), int_arg("--seq"), "--note", "--on"),
            ),
            "task-skip": (
                "skip a plan task (gate tasks still block)",
                _task_status("skipped"),
                (req("--plan"), int_arg("--seq"), "--note", "--on"),
            ),
            "task-block": (
                "mark a plan task blocked",
                _task_status("blocked"),
                (req("--plan"), int_arg("--seq"), "--note", "--on"),
            ),
            "task-reopen": (
                "reopen a plan task",
                _task_status("pending"),
                (req("--plan"), int_arg("--seq"), "--note", "--on"),
            ),
            "task-assign": (
                "name a plan task owner",
                lambda db, a: (
                    onboarding_plans.assign_task(db, c.actor_from(a), a.plan, a.seq, a.owner),
                    0,
                ),
                (req("--plan"), int_arg("--seq"), req("--owner")),
            ),
            "readiness": (
                "go-live gate for a plan (exit 1 when not ready)",
                _readiness,
                (req("--plan"), "--as-of"),
            ),
            "overdue": (
                "overdue tasks with escalation (exit 1 when any)",
                lambda db, a: c.negative(onboarding_plans.overdue_tasks(db, a.as_of, a.limit)),
                ("--as-of", LIMIT),
            ),
            "plan-hold": (
                "put a plan on hold",
                c.status_handler(onboarding_plans.set_plan_status, "on_hold"),
                ("code",),
            ),
            "plan-resume": (
                "resume a held plan",
                c.status_handler(onboarding_plans.set_plan_status, "active"),
                ("code",),
            ),
            "plan-complete": (
                "complete a plan through its gate",
                c.status_handler(onboarding_plans.set_plan_status, "completed"),
                ("code",),
            ),
            "summary": (
                "fleet plan summary (exit 1 on overdue gate tasks)",
                _plan_summary,
                ("--as-of",),
            ),
            "plan-cancel": (
                "cancel a plan",
                c.status_handler(onboarding_plans.set_plan_status, "cancelled"),
                ("code",),
            ),
        },
    )


# --- health-score ----------------------------------------------------------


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


# --- churn -----------------------------------------------------------------


def _churn_assess(db: Database, a: Args) -> Result:
    if a.code:
        row = churn.assess_churn(db, c.actor_from(a), a.code, a.customer, a.as_of)
        return row, 1 if row["band"] in ("high", "critical") else 0
    result = churn.assess_live(db, a.customer, a.as_of)
    return result, 1 if result["band"] in ("high", "critical") else 0


def _movement(db: Database, a: Args) -> Result:
    rows = churn.risk_movement(db, a.customer)
    return rows, 1 if any((row["delta"] or 0) > 0 for row in rows) else 0


def _fleet(db: Database, a: Args) -> Result:
    rows = health_history.fleet_health(db, a.band)
    if a.below_watch:
        rows = [row for row in rows if int(row["score"]) < 55]
        return rows, 1 if rows else 0
    return rows, 0


def _assess_all(db: Database, a: Args) -> Result:
    result = churn.assess_all(db, c.actor_from(a), a.code_prefix, a.as_of)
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
                lambda db, a: c.negative(churn.watchlist(db, a.min_band)),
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
    from linenloop.cli import success_sales

    _register_onboard(groups)
    _register_health(groups)
    _register_churn(groups)
    success_sales.register_groups(groups)
