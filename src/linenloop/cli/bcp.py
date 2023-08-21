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


def _bcp_list(db: Database, a: Args) -> Result:
    return bcp_plans.list_plans(db, a.status, a.plant, a.process, a.limit), 0


def _bcp_status(db: Database, a: Args) -> Result:
    return bcp_plans.set_plan_status(db, c.actor_from(a), a.code, a.status), 0


def _bcp_review(db: Database, a: Args) -> Result:
    return bcp_plans.review_plan(
        db, c.actor_from(a), a.code, a.reviewed_on, a.next_review_on, a.version_label
    ), 0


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


def _bcp_dependencies(db: Database, a: Args) -> Result:
    return bcp_plans.list_dependencies(db, a.plan, a.criticality, a.limit), 0


def _bcp_dependency_risks(db: Database, a: Args) -> Result:
    return c.negative(bcp_plans.dependency_risks(db))


def _bcp_exercise_schedule(db: Database, a: Args) -> Result:
    return bcp_exercises.schedule_exercise(
        db, c.actor_from(a), a.code, a.plan, a.kind, a.scheduled_on
    ), 0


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


def _bcp_exercises(db: Database, a: Args) -> Result:
    return bcp_exercises.list_exercises(db, a.plan, a.status, a.limit), 0


def _bcp_finding_add(db: Database, a: Args) -> Result:
    return bcp_exercises.add_finding(
        db,
        c.actor_from(a),
        a.code,
        a.exercise,
        a.severity,
        a.description,
        a.due_on,
        owner_code=a.owner,
        corrective_action_code=a.action,
    ), 0


def _bcp_findings(db: Database, a: Args) -> Result:
    return bcp_exercises.list_findings(db, a.status, a.plan, a.limit), 0


def _bcp_finding_status(db: Database, a: Args) -> Result:
    return bcp_exercises.set_finding_status(db, c.actor_from(a), a.code, a.status, a.on), 0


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
                _bcp_status,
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
                _bcp_finding_status,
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
