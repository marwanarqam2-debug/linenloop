"""Audit management command group (``audit-mgmt``; ``audit`` is the trail)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import audit_findings, audit_mgmt
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- audit-mgmt -----------------------------------------------------------


def _audit_plan(db: Database, a: Args) -> Result:
    return audit_mgmt.plan_audit(
        db,
        c.actor_from(a),
        a.code,
        a.kind,
        a.title,
        a.planned_start_on,
        a.planned_end_on,
        scope=a.scope or "",
        auditor=a.auditor or "",
        lead_code=a.lead,
        plant_code=a.plant,
    ), 0


def _audit_list(db: Database, a: Args) -> Result:
    return audit_mgmt.list_audits(db, a.status, a.kind, a.plant, a.limit), 0


def _audit_start(db: Database, a: Args) -> Result:
    return audit_mgmt.start_audit(db, c.actor_from(a), a.code, a.actual_start_on), 0


def _audit_status(db: Database, a: Args) -> Result:
    return audit_mgmt.set_audit_status(db, c.actor_from(a), a.code, a.status), 0


def _audit_complete(db: Database, a: Args) -> Result:
    return audit_mgmt.complete_audit(
        db, c.actor_from(a), a.code, a.actual_end_on, a.report_reference, a.opinion
    ), 0


def _audit_programme(db: Database, a: Args) -> Result:
    return audit_mgmt.audit_programme(db, a.period_start, a.period_end), 0


def _finding_add(db: Database, a: Args) -> Result:
    return audit_findings.add_finding(
        db,
        c.actor_from(a),
        a.code,
        a.audit,
        a.severity,
        a.title,
        a.due_on,
        category=a.category,
        description=a.description or "",
        recommendation=a.recommendation or "",
        owner_code=a.owner,
        corrective_action_code=a.action,
        repeat_of_code=a.repeat_of,
    ), 0


def _finding_list(db: Database, a: Args) -> Result:
    return audit_findings.list_findings(db, a.status, a.severity, a.audit, a.owner, a.limit), 0


def _finding_respond(db: Database, a: Args) -> Result:
    return audit_findings.respond_to_finding(
        db, c.actor_from(a), a.code, a.response, a.response_on, a.due_on
    ), 0


def _finding_status(db: Database, a: Args) -> Result:
    return audit_findings.set_finding_status(db, c.actor_from(a), a.code, a.status), 0


def _finding_verify(db: Database, a: Args) -> Result:
    result = audit_findings.verify_finding(
        db, c.actor_from(a), a.code, a.verified_on, a.notes or "", passed=not a.failed
    )
    return result, 1 if a.failed else 0


def _findings_overdue(db: Database, a: Args) -> Result:
    return c.negative(audit_findings.overdue_findings(db, a.as_of))


def _findings_ageing(db: Database, a: Args) -> Result:
    rows = audit_findings.findings_ageing(db, a.as_of)
    overdue = sum(int(row["findings"]) for row in rows if row["bucket"] != "not_due")
    return rows, 1 if overdue else 0


def _findings_summary(db: Database, a: Args) -> Result:
    return audit_findings.findings_summary(db), 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "audit-mgmt", "audit engagements, findings, follow-up")
    c.register_table(
        g,
        {
            "plan": (
                "plan an internal or external audit",
                _audit_plan,
                (
                    req("--code"),
                    req("--kind"),
                    req("--title"),
                    req("--planned-start-on"),
                    req("--planned-end-on"),
                    "--scope",
                    "--auditor",
                    "--lead",
                    "--plant",
                ),
            ),
            "show": (
                "show one audit engagement",
                lambda db, a: (audit_mgmt.get_audit(db, a.code), 0),
                ("code",),
            ),
            "list": (
                "list audit engagements",
                _audit_list,
                ("--status", "--kind", "--plant", LIMIT),
            ),
            "start": ("start fieldwork", _audit_start, ("code", req("--actual-start-on"))),
            "status": (
                "move an audit to reporting/cancelled",
                _audit_status,
                ("code", req("--status")),
            ),
            "complete": (
                "complete an audit with report reference and opinion",
                _audit_complete,
                ("code", req("--actual-end-on"), req("--report-reference"), req("--opinion")),
            ),
            "programme": (
                "planned vs completed audits in a period",
                _audit_programme,
                (req("--period-start"), req("--period-end")),
            ),
            "finding-add": (
                "add a finding to an audit under way",
                _finding_add,
                (
                    req("--code"),
                    req("--audit"),
                    req("--severity"),
                    req("--title"),
                    req("--due-on"),
                    dft("--category", "operational"),
                    "--description",
                    "--recommendation",
                    "--owner",
                    "--action",
                    "--repeat-of",
                ),
            ),
            "finding-show": (
                "show one finding",
                lambda db, a: (audit_findings.get_finding(db, a.code), 0),
                ("code",),
            ),
            "findings": (
                "list findings",
                _finding_list,
                ("--status", "--severity", "--audit", "--owner", LIMIT),
            ),
            "finding-respond": (
                "record the management response",
                _finding_respond,
                ("code", req("--response"), req("--response-on"), "--due-on"),
            ),
            "finding-status": (
                "move a finding (in_progress/ready_for_verification/accepted_risk)",
                _finding_status,
                ("code", req("--status")),
            ),
            "finding-verify": (
                "follow-up verification (exit 1 when it fails)",
                _finding_verify,
                ("code", req("--verified-on"), "--notes", flag("--failed")),
            ),
            "findings-overdue": (
                "overdue findings (exit 1 when any)",
                _findings_overdue,
                ("--as-of",),
            ),
            "findings-ageing": (
                "open findings ageing (exit 1 when any overdue)",
                _findings_ageing,
                ("--as-of",),
            ),
            "findings-summary": ("findings by severity and status", _findings_summary, ()),
        },
    )
