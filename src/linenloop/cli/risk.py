"""Risk register command group."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import risk_controls, risk_register, risk_reports
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- risk -----------------------------------------------------------------


def _risk_add(db: Database, a: Args) -> Result:
    return risk_register.add_risk(
        db,
        c.actor_from(a),
        a.code,
        a.title,
        a.category,
        a.inherent_likelihood,
        a.inherent_impact,
        a.residual_likelihood,
        a.residual_impact,
        a.identified_on,
        a.review_due_on,
        owner_code=a.owner,
        plant_code=a.plant,
        incident_code=a.incident,
        treatment=a.treatment,
        description=a.description or "",
        cause=a.cause or "",
        consequence=a.consequence or "",
    ), 0


_risk_list = c.call_handler(
    risk_register.list_risks, "status", "category", "owner", "plant", "limit"
)


_risk_rescore = c.call_handler(
    risk_register.rescore_risk,
    "code",
    "inherent_likelihood",
    "inherent_impact",
    "residual_likelihood",
    "residual_impact",
    actor=True,
)


def _risk_appetite(db: Database, a: Args) -> Result:
    if a.category and a.max_residual_score is not None:
        return risk_register.set_appetite(db, c.actor_from(a), a.category, a.max_residual_score), 0
    return risk_register.list_appetite(db), 0


_risk_control_add = c.call_handler(
    risk_controls.add_control,
    "code",
    "risk",
    "kind",
    "description",
    actor=True,
    kw={
        "owner_code": "owner",
        "corrective_action_code": "action",
        "effectiveness": "effectiveness",
        "status": "status",
        "test_due_on": "test_due_on",
    },
)


_risk_controls = c.call_handler(risk_controls.list_controls, "risk", "status", "limit")


def _risk_control_test(db: Database, a: Args) -> Result:
    result = risk_controls.test_control(
        db, c.actor_from(a), a.code, a.result, a.tested_on, a.next_test_due_on
    )
    return result, 0 if a.result == "pass" else 1


def _risk_review(db: Database, a: Args) -> Result:
    return risk_controls.review_risk(
        db,
        c.actor_from(a),
        a.code,
        a.risk,
        a.reviewed_on,
        a.outcome,
        a.next_review_on,
        a.notes or "",
    ), 0


_risk_reviews = c.call_handler(risk_controls.list_reviews, "risk", "limit")


def _risk_heatmap(db: Database, a: Args) -> Result:
    result = risk_reports.heat_map(db, a.category)
    bands = result["bands"]
    extreme = bands["extreme"] if isinstance(bands, dict) else 0
    return result, 1 if extreme else 0


def _risk_breaches(db: Database, a: Args) -> Result:
    return c.negative(risk_reports.appetite_breaches(db))


def _risk_currency(db: Database, a: Args) -> Result:
    rows = risk_reports.review_currency(db, a.as_of, a.within_days)
    return rows, 1 if any(row["overdue"] for row in rows) else 0


def _risk_summary(db: Database, a: Args) -> Result:
    rows = risk_reports.category_summary(db)
    return rows, 1 if any(row["breaching"] for row in rows) else 0


def _risk_control_health(db: Database, a: Args) -> Result:
    result = risk_reports.control_health(db, a.as_of)
    problems = result["problem_controls"]
    return result, 1 if problems else 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "risk", "risk register, controls, appetite, heat map")
    c.register_table(
        g,
        {
            "add": (
                "add a scored risk (inherent and residual likelihood x impact)",
                _risk_add,
                (
                    req("--code"),
                    req("--title"),
                    req("--category"),
                    int_arg("--inherent-likelihood"),
                    int_arg("--inherent-impact"),
                    int_arg("--residual-likelihood"),
                    int_arg("--residual-impact"),
                    req("--identified-on"),
                    req("--review-due-on"),
                    "--owner",
                    "--plant",
                    "--incident",
                    dft("--treatment", "mitigate"),
                    "--description",
                    "--cause",
                    "--consequence",
                ),
            ),
            "rescore": (
                "rescore a risk",
                _risk_rescore,
                (
                    "code",
                    int_arg("--inherent-likelihood"),
                    int_arg("--inherent-impact"),
                    int_arg("--residual-likelihood"),
                    int_arg("--residual-impact"),
                ),
            ),
            "status": (
                "move a risk to a status (open/monitoring/accepted/closed)",
                c.arg_status_extra_handler(risk_register.set_risk_status, "on"),
                ("code", req("--status"), "--on"),
            ),
            "appetite": (
                "list category appetite, or set it with --category/--max-residual-score",
                _risk_appetite,
                ("--category", ("--max-residual-score", {"type": int})),
            ),
            "control-add": (
                "link a control to a risk",
                _risk_control_add,
                (
                    req("--code"),
                    req("--risk"),
                    req("--kind"),
                    req("--description"),
                    "--owner",
                    "--action",
                    int_arg("--effectiveness", 3),
                    dft("--status", "planned"),
                    "--test-due-on",
                ),
            ),
            "controls": ("list risk controls", _risk_controls, ("--risk", "--status", LIMIT)),
            "control-test": (
                "record a control test (exit 1 on fail)",
                _risk_control_test,
                ("code", req("--result"), req("--tested-on"), "--next-test-due-on"),
            ),
            "control-retire": (
                "retire a control",
                lambda db, a: (risk_controls.retire_control(db, c.actor_from(a), a.code), 0),
                ("code",),
            ),
            "review": (
                "record a risk review and move its due date",
                _risk_review,
                (
                    req("--code"),
                    req("--risk"),
                    req("--reviewed-on"),
                    req("--outcome"),
                    req("--next-review-on"),
                    "--notes",
                ),
            ),
            "reviews": ("list risk reviews", _risk_reviews, ("--risk", LIMIT)),
            "heatmap": (
                "residual heat map (exit 1 when extreme risks exist)",
                _risk_heatmap,
                ("--category",),
            ),
            "breaches": ("risks breaching category appetite (exit 1 when any)", _risk_breaches, ()),
            "currency": (
                "risks due for review (exit 1 when any overdue)",
                _risk_currency,
                ("--as-of", int_arg("--within-days", 30)),
            ),
            "summary": (
                "per-category risk summary (exit 1 when a category breaches)",
                _risk_summary,
                (),
            ),
            "control-health": (
                "control coverage and problem controls (exit 1 on problems)",
                _risk_control_health,
                ("--as-of",),
            ),
        },
    )
    c.show_leaf(g, "risk", risk_register.get_risk)
    c.list_leaf(
        g,
        "list risks by residual score",
        _risk_list,
        "--status",
        "--category",
        "--owner",
        "--plant",
    )
