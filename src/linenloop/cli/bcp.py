"""Business continuity command group."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import bcp_exercises, bcp_plans
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- bcp ------------------------------------------------------------------


def _bcp_add(db: Database, a: Args) -> Result:
    return bcp_plans.add_plan(
        db,
        c.actor_from(a),
        a.code,
        a.title,
        a.process,
        a.rto_minutes,
        a.review_due_on,
        plant_code=a.plant,
        owner_code=a.owner,
        rpo_minutes=a.rpo_minutes,
        max_tolerable_downtime_minutes=a.max_downtime_minutes,
        version_label=a.version_label,
        activation_criteria=a.activation_criteria or "",
        recovery_strategy=a.recovery_strategy or "",
    ), 0


_bcp_list = c.call_handler(bcp_plans.list_plans, "status", "plant", "process", "limit")


_bcp_review = c.call_handler(
    bcp_plans.review_plan, "code", "reviewed_on", "next_review_on", "version_label", actor=True
)


def _bcp_dependency_add(db: Database, a: Args) -> Result:
    return bcp_plans.add_dependency(
        db,
        c.actor_from(a),
        a.code,
        a.plan,
        a.kind,
        a.name,
        dependency_plan_code=a.depends_on_plan,
        criticality=a.criticality,
        workaround=a.workaround or "",
        recovery_minutes=a.recovery_minutes,
    ), 0


_bcp_dependencies = c.call_handler(bcp_plans.list_dependencies, "plan", "criticality", "limit")


def _bcp_dependency_risks(db: Database, a: Args) -> Result:
    return c.negative(bcp_plans.dependency_risks(db))


_bcp_exercise_schedule = c.call_handler(
    bcp_exercises.schedule_exercise, "code", "plan", "kind", "scheduled_on", actor=True
)


def _bcp_exercise_conduct(db: Database, a: Args) -> Result:
    result = bcp_exercises.conduct_exercise(
        db,
        c.actor_from(a),
        a.code,
        a.conducted_on,
        a.result,
        participants=a.participants,
        achieved_rto_minutes=a.achieved_rto_minutes,
        summary=a.summary or "",
    )
    return result, 0 if a.result == "pass" else 1


_bcp_exercises = c.call_handler(bcp_exercises.list_exercises, "plan", "status", "limit")


_bcp_finding_add = c.call_handler(
    bcp_exercises.add_finding,
    "code",
    "exercise",
    "severity",
    "description",
    "due_on",
    actor=True,
    kw={"owner_code": "owner", "corrective_action_code": "action"},
)


_bcp_findings = c.call_handler(bcp_exercises.list_findings, "status", "plan", "limit")


def _bcp_currency(db: Database, a: Args) -> Result:
    rows = bcp_exercises.plan_currency(db, a.as_of, a.exercise_max_age_days)
    return rows, 1 if any(not row["current"] for row in rows) else 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "bcp", "business continuity plans, exercises, findings")
    c.register_table(
        g,
        {
            "add": (
                "add a continuity plan with recovery objectives",
                _bcp_add,
                (
                    req("--code"),
                    req("--title"),
                    req("--process"),
                    int_arg("--rto-minutes"),
                    req("--review-due-on"),
                    "--plant",
                    "--owner",
                    int_arg("--rpo-minutes", 0),
                    int_arg("--max-downtime-minutes", 0),
                    dft("--version-label", "1"),
                    "--activation-criteria",
                    "--recovery-strategy",
                ),
            ),
            "status": (
                "move a plan to a status (draft/active/retired)",
                c.arg_status_handler(bcp_plans.set_plan_status),
                ("code", req("--status")),
            ),
            "review": (
                "record a plan review and move its due date",
                _bcp_review,
                ("code", req("--reviewed-on"), req("--next-review-on"), "--version-label"),
            ),
            "dependency-add": (
                "add a plan dependency (plan dependencies are cycle-checked)",
                _bcp_dependency_add,
                (
                    req("--code"),
                    req("--plan"),
                    req("--kind"),
                    req("--name"),
                    "--depends-on-plan",
                    dft("--criticality", "important"),
                    "--workaround",
                    int_arg("--recovery-minutes", 0),
                ),
            ),
            "dependencies": (
                "list plan dependencies",
                _bcp_dependencies,
                ("--plan", "--criticality", LIMIT),
            ),
            "dependency-risks": (
                "critical dependencies without workaround (exit 1 when any)",
                _bcp_dependency_risks,
                (),
            ),
            "exercise-schedule": (
                "schedule a continuity exercise",
                _bcp_exercise_schedule,
                (req("--code"), req("--plan"), req("--kind"), req("--scheduled-on")),
            ),
            "exercise-conduct": (
                "conduct an exercise (exit 1 unless pass)",
                _bcp_exercise_conduct,
                (
                    "code",
                    req("--conducted-on"),
                    req("--result"),
                    int_arg("--participants", 0),
                    ("--achieved-rto-minutes", {"type": int}),
                    "--summary",
                ),
            ),
            "exercise-cancel": (
                "cancel a planned exercise",
                lambda db, a: (bcp_exercises.cancel_exercise(db, c.actor_from(a), a.code), 0),
                ("code",),
            ),
            "exercises": ("list exercises", _bcp_exercises, ("--plan", "--status", LIMIT)),
            "finding-add": (
                "add an exercise finding",
                _bcp_finding_add,
                (
                    req("--code"),
                    req("--exercise"),
                    req("--severity"),
                    req("--description"),
                    req("--due-on"),
                    "--owner",
                    "--action",
                ),
            ),
            "findings": ("list exercise findings", _bcp_findings, ("--status", "--plan", LIMIT)),
            "finding-status": (
                "move an exercise finding (open/in_progress/resolved/verified/cancelled)",
                c.arg_status_extra_handler(bcp_exercises.set_finding_status, "on"),
                ("code", req("--status"), "--on"),
            ),
            "currency": (
                "plan currency report (exit 1 when any plan is not current)",
                _bcp_currency,
                ("--as-of", int_arg("--exercise-max-age-days", 365)),
            ),
        },
    )
    c.show_leaf(g, "continuity plan", bcp_plans.get_plan)
    c.list_leaf(g, "list continuity plans", _bcp_list, "--status", "--plant", "--process")
