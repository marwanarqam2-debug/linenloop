"""Catering leaves for hygiene, soil, loss, seasons and billing.

Exit 1 marks findings an operator must act on: a completed audit
that did not pass, overdue corrective actions, heavy soil, a loss
summary with disputed money, a scorecard with attention items, a
billing run that does not reconcile. Typed errors stay exit 2.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    fb_billing,
    fb_hygiene,
    fb_hygiene_actions,
    fb_loss,
    fb_seasons,
    fb_soil,
    foodbev_reports,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import StateError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG
PERIOD = c.PERIOD_ARGS


def _audit_add(db: Database, a: Args) -> Result:
    return fb_hygiene.add_audit(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.auditor,
        a.scheduled_on,
        a.threshold_bps,
        programme_code=a.programme,
    ), 0


def _audit_item(db: Database, a: Args) -> Result:
    return fb_hygiene.add_audit_item(
        db, c.actor_from(a), a.code, a.category, a.label, a.max_points, critical=bool(a.critical)
    ), 0


def _audit_start(db: Database, a: Args) -> Result:
    return fb_hygiene.start_audit(db, c.actor_from(a), a.code, a.on), 0


def _audit_score(db: Database, a: Args) -> Result:
    return fb_hygiene.score_item(
        db, c.actor_from(a), a.code, a.item_id, a.score, a.evidence or ""
    ), 0


def _audit_complete(db: Database, a: Args) -> Result:
    row = fb_hygiene.complete_audit(db, c.actor_from(a), a.code, a.on)
    return row, 0 if row["outcome"] == "pass" else 1


def _audit_show(db: Database, a: Args) -> Result:
    row = fb_hygiene.get_audit(db, a.code)
    bad = row["outcome"] not in (None, "pass") or bool(row["open_actions"])
    return row, 1 if bad else 0


def _action_add(db: Database, a: Args) -> Result:
    return fb_hygiene_actions.add_action(
        db, c.actor_from(a), a.code, a.description, a.owner, a.due_on, a.severity
    ), 0


def _action_status(db: Database, a: Args) -> Result:
    return fb_hygiene_actions.set_action_status(
        db, c.actor_from(a), a.code, a.action_id, a.status, a.on
    ), 0


def _reaudit(db: Database, a: Args) -> Result:
    return fb_hygiene_actions.schedule_reaudit(
        db, c.actor_from(a), a.code, a.new_code, a.within_days, a.auditor
    ), 0


def _hygiene_overdue(db: Database, a: Args) -> Result:
    rows = fb_hygiene_actions.overdue_actions(db, a.as_of, a.limit)
    return rows, 1 if rows else 0


def _soil_assess(db: Database, a: Args) -> Result:
    row = fb_soil.assess_soil(
        db, c.actor_from(a), a.code, a.programme, a.item, a.on, a.pieces, a.score, a.grade
    )
    return row, 1 if row["grade"] in ("heavy", "grease_caked") else 0


def _soil_apply(db: Database, a: Args) -> Result:
    return fb_soil.apply_assessment(db, c.actor_from(a), a.code), 0


def _soil_list(db: Database, a: Args) -> Result:
    rows = fb_soil.list_assessments(db, a.status, a.programme, a.limit)
    return rows, 1 if any(r["status"] == "recorded" for r in rows) else 0


def _loss_report(db: Database, a: Args) -> Result:
    return fb_loss.report_loss(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.item,
        a.kind,
        a.quantity,
        a.occurred_on,
        a.discovered_on,
        a.charge_bps,
    ), 0


def _loss_status(db: Database, a: Args) -> Result:
    return fb_loss.set_loss_status(db, c.actor_from(a), a.code, a.status, a.reason or ""), 0


def _loss_summary(db: Database, a: Args) -> Result:
    summary = fb_loss.loss_summary(db, a.customer, a.site, a.period_start, a.period_end)
    return summary, 1 if summary["disputed_cents"] or summary["pending_cents"] else 0


def _season_add(db: Database, a: Args) -> Result:
    return fb_seasons.add_season(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.name,
        a.style,
        a.starts_on,
        a.ends_on,
        a.covers_multiplier_bps,
    ), 0


def _season_line(db: Database, a: Args) -> Result:
    return fb_seasons.set_season_line(db, c.actor_from(a), a.code, a.item, a.multiplier_bps), 0


def _season_status(db: Database, a: Args) -> Result:
    return fb_seasons.set_season_status(db, c.actor_from(a), a.code, a.status), 0


def _season_forecast(db: Database, a: Args) -> Result:
    report = fb_seasons.forecast(db, a.programme, a.period_start, a.period_end)
    days = report["days"]
    if not isinstance(days, list):  # forecast always returns day rows
        raise StateError("season forecast returned no day rows")
    return report, 1 if any(d["season_code"] is None for d in days) else 0


def _billing_create(db: Database, a: Args) -> Result:
    return fb_billing.create_billing_run(
        db, c.actor_from(a), a.code, a.group, a.period_start, a.period_end, a.discount_bps
    ), 0


def _billing_show(db: Database, a: Args) -> Result:
    row = fb_billing.get_billing_run(db, a.code)
    return row, 0 if row["reconciled"] else 1


def _billing_finalise(db: Database, a: Args) -> Result:
    return fb_billing.set_billing_run_status(db, c.actor_from(a), a.code, "finalised"), 0


def _billing_cancel(db: Database, a: Args) -> Result:
    return fb_billing.set_billing_run_status(db, c.actor_from(a), a.code, "cancelled"), 0


def _scorecard(db: Database, a: Args) -> Result:
    card = foodbev_reports.site_scorecard(db, a.customer, a.site, a.period_start, a.period_end)
    return card, 1 if card["attention"] else 0


def register(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "hygiene-audit-add": (
                "schedule a hygiene audit",
                _audit_add,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    req("--auditor"),
                    req("--scheduled-on"),
                    int_arg("--threshold-bps"),
                    ("--programme", {}),
                ),
            ),
            "hygiene-item-add": (
                "add a checklist item",
                _audit_item,
                (
                    "code",
                    req("--category"),
                    req("--label"),
                    int_arg("--max-points"),
                    c.flag("--critical"),
                ),
            ),
            "hygiene-start": ("start a hygiene audit", _audit_start, ("code", req("--on"))),
            "hygiene-score": (
                "score a checklist item",
                _audit_score,
                ("code", int_arg("--item-id"), int_arg("--score"), ("--evidence", {})),
            ),
            "hygiene-complete": (
                "complete a hygiene audit",
                _audit_complete,
                ("code", req("--on")),
            ),
            "hygiene-show": ("show a hygiene audit", _audit_show, ("code",)),
            "hygiene-action-add": (
                "add a corrective action",
                _action_add,
                ("code", req("--description"), req("--owner"), req("--due-on"), req("--severity")),
            ),
            "hygiene-action-status": (
                "move a corrective action",
                _action_status,
                ("code", int_arg("--action-id"), req("--status"), req("--on")),
            ),
            "hygiene-reaudit": (
                "schedule a re-audit",
                _reaudit,
                ("code", req("--new-code"), int_arg("--within-days"), req("--auditor")),
            ),
            "hygiene-overdue": (
                "overdue corrective actions",
                _hygiene_overdue,
                (req("--as-of"), LIMIT),
            ),
            "soil-assess": (
                "grade a soiled batch",
                _soil_assess,
                (
                    "code",
                    req("--programme"),
                    req("--item"),
                    req("--on"),
                    int_arg("--pieces"),
                    int_arg("--score"),
                    req("--grade"),
                ),
            ),
            "soil-apply": ("apply a soil grade to the line", _soil_apply, ("code",)),
            "soil-list": (
                "list soil assessments",
                _soil_list,
                (("--status", {}), ("--programme", {}), LIMIT),
            ),
            "loss-report": (
                "report loss or breakage",
                _loss_report,
                (
                    "code",
                    req("--programme"),
                    req("--item"),
                    req("--kind"),
                    int_arg("--quantity"),
                    req("--occurred-on"),
                    req("--discovered-on"),
                    int_arg("--charge-bps"),
                ),
            ),
            "loss-status": (
                "move a loss event",
                _loss_status,
                ("code", req("--status"), ("--reason", {})),
            ),
            "loss-summary": (
                "site loss summary",
                _loss_summary,
                (req("--customer"), req("--site"), *PERIOD),
            ),
            "season-add": (
                "draft a menu season",
                _season_add,
                (
                    "code",
                    req("--programme"),
                    req("--name"),
                    req("--style"),
                    req("--starts-on"),
                    req("--ends-on"),
                    int_arg("--covers-multiplier-bps"),
                ),
            ),
            "season-line-set": (
                "set a season item multiplier",
                _season_line,
                ("code", req("--item"), int_arg("--multiplier-bps")),
            ),
            "season-status": ("move a menu season", _season_status, ("code", req("--status"))),
            "season-forecast": (
                "forecast seasonal demand",
                _season_forecast,
                (req("--programme"), *PERIOD),
            ),
            "billing-run-create": (
                "create a central billing run",
                _billing_create,
                ("code", req("--group"), *PERIOD, int_arg("--discount-bps")),
            ),
            "billing-run-show": ("show a billing run", _billing_show, ("code",)),
            "billing-run-finalise": ("finalise a billing run", _billing_finalise, ("code",)),
            "billing-run-cancel": ("cancel a billing run", _billing_cancel, ("code",)),
            "site-scorecard": (
                "site scorecard",
                _scorecard,
                (req("--customer"), req("--site"), *PERIOD),
            ),
        },
    )
