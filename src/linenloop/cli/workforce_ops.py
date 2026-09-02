"""Workforce leaves for overtime, payroll preparation and absence.

Split from :mod:`linenloop.cli.workforce` at the size boundary; both
register into the one ``workforce`` group. Exit-1 negatives: an
optimised plan with unfilled minutes, a payroll export whose hash no
longer matches, and Bradford rows in the high bands. Allowances are
entered as decimal money and stored as integer cents, like every
other amount in the CLI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import absence_analytics as absence
from linenloop import absence_reports, overtime_reports, payroll_export
from linenloop import overtime_optimisation as overtime
from linenloop import payroll_prep as payroll
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
PERIOD = c.spec("@period")
_PAYROLL_SPEC = "@period premium-bps:int=5000 night-allowance:default=0 weekend-allowance:default=0"
_ALLOWANCES = (("night_allowance", "night allowance"), ("weekend_allowance", "weekend allowance"))


def _payroll_export(db: Database, a: Args) -> Result:
    result = payroll_export.export_run(db, c.actor_from(a), a.code, a.format)
    return {
        key: result[key]
        for key in ("code", "status", "export_format", "export_hash", "gross_cents", "export_body")
    }, 0


def _bradford(db: Database, a: Args) -> Result:
    rows = absence_reports.bradford_report(db, a.period_start, a.period_end, a.min_factor)
    high = any(row["band"] in ("high", "very_high") for row in rows)
    return rows, 1 if high else 0


def _scenarios(db: Database, a: Args) -> Result:
    try:
        rates = [int(part.strip()) for part in a.rates.split(",") if part.strip()]
    except ValueError:
        raise ValidationError(f"rates are comma-separated basis points: {a.rates!r}") from None
    return overtime_reports.scenario_preview(db, a.code, rates), 0


def _register_overtime(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "plan-create": (
                "create an overtime demand plan",
                call(
                    overtime.create_plan,
                    "code",
                    "role",
                    "period_start",
                    "period_end",
                    "demand_minutes",
                    "plant",
                    "skill",
                    "min_level",
                    "premium_bps",
                    "max_overtime_minutes",
                    actor=True,
                ),
                c.spec(
                    "code! role! @period demand-minutes:int! plant skill",
                    "min-level:int=1 premium-bps:int=5000 max-overtime-minutes:int=0",
                ),
            ),
            "plans": (
                "list overtime plans",
                call(overtime.list_plans, "status", "role", "limit"),
                c.spec("status role @limit"),
            ),
            "plan-show": (
                "show one overtime plan",
                call(overtime.get_plan, "code"),
                c.spec("=code"),
            ),
            "plan-gap": (
                "demand versus roster for a plan",
                call(overtime.demand_gap, "code"),
                c.spec("=code"),
            ),
            "plan-optimise": (
                "buy cheapest compliant cover (exit 1 when unfilled)",
                call(
                    overtime.optimise_plan,
                    "code",
                    actor=True,
                    negative_key="unfilled_minutes",
                ),
                c.spec("=code"),
            ),
            "plan-allocations": (
                "allocations of an optimised plan",
                call(overtime.list_allocations, "code"),
                c.spec("=code"),
            ),
            "plan-summary": (
                "plan economics and spread",
                call(overtime_reports.plan_summary, "code"),
                c.spec("=code"),
            ),
            "plan-approve": (
                "approve an optimised plan",
                c.status_handler(overtime.set_plan_status, "approved"),
                c.spec("=code"),
            ),
            "plan-cancel": (
                "cancel an overtime plan",
                c.status_handler(overtime.set_plan_status, "cancelled"),
                c.spec("=code"),
            ),
            "plan-reopen": (
                "reopen a plan to draft",
                c.status_handler(overtime.set_plan_status, "draft"),
                c.spec("=code"),
            ),
            "plan-scenarios": (
                "shortfall cost at other premium rates",
                _scenarios,
                c.spec("=code rates!"),
            ),
            "overtime-overview": (
                "overtime demand and premium over a period",
                call(overtime_reports.overtime_overview, "period_start", "period_end"),
                PERIOD,
            ),
        },
    )


def _register_payroll(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "payroll-preview": (
                "preview payroll lines without writing",
                call(
                    payroll.preview_payroll,
                    "period_start",
                    "period_end",
                    "premium_bps",
                    "night_allowance",
                    "weekend_allowance",
                    money=_ALLOWANCES,
                ),
                c.spec(_PAYROLL_SPEC),
            ),
            "payroll-prepare": (
                "prepare a draft payroll run",
                call(
                    payroll.prepare_run,
                    "code",
                    "period_start",
                    "period_end",
                    "premium_bps",
                    "night_allowance",
                    "weekend_allowance",
                    actor=True,
                    money=_ALLOWANCES,
                ),
                c.spec("code!", _PAYROLL_SPEC),
            ),
            "payroll-runs": (
                "list payroll runs",
                call(payroll.list_runs, "status", "limit"),
                c.spec("status @limit"),
            ),
            "payroll-show": (
                "show one payroll run",
                call(payroll.get_run, "code"),
                c.spec("=code"),
            ),
            "payroll-lines": (
                "lines of a payroll run",
                call(payroll.list_lines, "code"),
                c.spec("=code"),
            ),
            "payroll-finalise": (
                "finalise a draft run",
                c.status_handler(payroll.set_run_status, "finalised"),
                c.spec("=code"),
            ),
            "payroll-cancel": (
                "cancel a payroll run",
                c.status_handler(payroll.set_run_status, "cancelled"),
                c.spec("=code"),
            ),
            "payroll-export": (
                "export a finalised run with its SHA-256",
                _payroll_export,
                c.spec("=code format:default=csv"),
            ),
            "payroll-verify": (
                "verify an export hash (exit 1 on mismatch)",
                call(payroll_export.verify_export, "code", negative_unless_key="matches"),
                c.spec("=code"),
            ),
            "payroll-compare": (
                "gross movement between two runs",
                call(payroll.compare_runs, "code_a", "code_b"),
                c.spec("code-a! code-b!"),
            ),
            "payroll-summary": (
                "payroll totals over a period",
                call(payroll.payroll_summary, "period_start", "period_end"),
                PERIOD,
            ),
        },
    )


def _register_absence(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "absence-report": (
                "report an absence case",
                call(
                    absence.report_absence,
                    "code",
                    "staff",
                    "kind",
                    "starts",
                    "ends",
                    "scheduled_minutes",
                    "reason",
                    "leave_id",
                    actor=True,
                ),
                c.spec(
                    "code! staff! kind! starts! ends! scheduled-minutes:int=0",
                    "reason:default= leave-id:int",
                ),
            ),
            "absences": (
                "list absence cases",
                call(absence.list_absences, "staff", "status", "kind", "limit"),
                c.spec("staff status kind @limit"),
            ),
            "absence-show": (
                "show one absence case with costs",
                call(absence.get_absence, "code"),
                c.spec("=code"),
            ),
            "absence-cover": (
                "record who covered an absence",
                call(absence.assign_cover, "code", "staff", "minutes", actor=True),
                c.spec("=code staff! minutes:int"),
            ),
            "absence-uncovered": (
                "mark an absence uncovered",
                c.status_handler(absence.set_absence_status, "uncovered"),
                c.spec("=code"),
            ),
            "absence-close": (
                "close an absence case",
                c.status_handler(absence.set_absence_status, "closed"),
                c.spec("=code"),
            ),
            "absence-cancel": (
                "cancel an absence case",
                c.status_handler(absence.set_absence_status, "cancelled"),
                c.spec("=code"),
            ),
            "bradford": (
                "Bradford factor report (exit 1 on high bands)",
                _bradford,
                c.spec("@period min-factor:int=0"),
            ),
            "patterns": (
                "absence patterns by weekday, kind and month",
                call(absence_reports.absence_patterns, "period_start", "period_end"),
                PERIOD,
            ),
            "absence-costs": (
                "cost of absence by plant and role",
                call(absence_reports.absence_costs, "period_start", "period_end"),
                PERIOD,
            ),
            "cover-success": (
                "absence cover success rates",
                call(absence_reports.cover_success, "period_start", "period_end"),
                PERIOD,
            ),
            "absence-rate": (
                "lost minutes against contracted minutes",
                call(absence_reports.absence_rate, "period_start", "period_end"),
                PERIOD,
            ),
            "triggers": (
                "absence review triggers (exit 1 when any)",
                call(
                    absence_reports.trigger_reviews,
                    "period_start",
                    "period_end",
                    negative_rows=True,
                ),
                PERIOD,
            ),
            "absence-overview": (
                "absence headline figures",
                call(absence_reports.absence_overview, "period_start", "period_end"),
                PERIOD,
            ),
        },
    )


def register_leaves(group: SubParsers) -> None:
    _register_overtime(group)
    _register_payroll(group)
    _register_absence(group)
