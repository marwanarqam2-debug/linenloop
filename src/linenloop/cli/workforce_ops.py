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
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
PERIOD = c.PERIOD_ARGS


def _optimise(db: Database, a: Args) -> Result:
    result = overtime.optimise_plan(db, c.actor_from(a), a.code)
    return result, 1 if int(result["unfilled_minutes"]) else 0


def _allowances(a: Args) -> tuple[int, int]:
    return (
        parse_cents(a.night_allowance, "night allowance"),
        parse_cents(a.weekend_allowance, "weekend allowance"),
    )


def _payroll_preview(db: Database, a: Args) -> Result:
    night, weekend = _allowances(a)
    return payroll.preview_payroll(
        db, a.period_start, a.period_end, a.premium_bps, night, weekend
    ), 0


def _payroll_prepare(db: Database, a: Args) -> Result:
    night, weekend = _allowances(a)
    return payroll.prepare_run(
        db, c.actor_from(a), a.code, a.period_start, a.period_end, a.premium_bps, night, weekend
    ), 0


def _payroll_export(db: Database, a: Args) -> Result:
    result = payroll_export.export_run(db, c.actor_from(a), a.code, a.format)
    return {
        key: result[key]
        for key in ("code", "status", "export_format", "export_hash", "gross_cents", "export_body")
    }, 0


def _payroll_verify(db: Database, a: Args) -> Result:
    result = payroll_export.verify_export(db, a.code)
    return result, 0 if int(result["matches"]) else 1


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


def _triggers(db: Database, a: Args) -> Result:
    rows = absence_reports.trigger_reviews(db, a.period_start, a.period_end)
    return rows, 1 if rows else 0


_PAYROLL_ARGS = (
    *PERIOD,
    int_arg("--premium-bps", 5000),
    dft("--night-allowance", "0"),
    dft("--weekend-allowance", "0"),
)


def _register_overtime(group: SubParsers) -> None:
    actor = c.actor_from
    c.register_table(
        group,
        {
            "plan-create": (
                "create an overtime demand plan",
                lambda db, a: (
                    overtime.create_plan(
                        db,
                        actor(a),
                        a.code,
                        a.role,
                        a.period_start,
                        a.period_end,
                        a.demand_minutes,
                        a.plant,
                        a.skill,
                        a.min_level,
                        a.premium_bps,
                        a.max_overtime_minutes,
                    ),
                    0,
                ),
                c.spec(
                    "code! role! @period demand-minutes:int! plant skill",
                    "min-level:int=1 premium-bps:int=5000 max-overtime-minutes:int=0",
                ),
            ),
            "plans": (
                "list overtime plans",
                lambda db, a: (overtime.list_plans(db, a.status, a.role, a.limit), 0),
                c.spec("status role @limit"),
            ),
            "plan-show": (
                "show one overtime plan",
                lambda db, a: (overtime.get_plan(db, a.code), 0),
                c.spec("=code"),
            ),
            "plan-gap": (
                "demand versus roster for a plan",
                lambda db, a: (overtime.demand_gap(db, a.code), 0),
                c.spec("=code"),
            ),
            "plan-optimise": (
                "buy cheapest compliant cover (exit 1 when unfilled)",
                _optimise,
                c.spec("=code"),
            ),
            "plan-allocations": (
                "allocations of an optimised plan",
                lambda db, a: (overtime.list_allocations(db, a.code), 0),
                c.spec("=code"),
            ),
            "plan-summary": (
                "plan economics and spread",
                lambda db, a: (overtime_reports.plan_summary(db, a.code), 0),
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
                lambda db, a: (
                    overtime_reports.overtime_overview(db, a.period_start, a.period_end),
                    0,
                ),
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
                _payroll_preview,
                _PAYROLL_ARGS,
            ),
            "payroll-prepare": (
                "prepare a draft payroll run",
                _payroll_prepare,
                (req("--code"), *_PAYROLL_ARGS),
            ),
            "payroll-runs": (
                "list payroll runs",
                lambda db, a: (payroll.list_runs(db, a.status, a.limit), 0),
                c.spec("status @limit"),
            ),
            "payroll-show": (
                "show one payroll run",
                lambda db, a: (payroll.get_run(db, a.code), 0),
                c.spec("=code"),
            ),
            "payroll-lines": (
                "lines of a payroll run",
                lambda db, a: (payroll.list_lines(db, a.code), 0),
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
                _payroll_verify,
                c.spec("=code"),
            ),
            "payroll-compare": (
                "gross movement between two runs",
                lambda db, a: (payroll.compare_runs(db, a.code_a, a.code_b), 0),
                c.spec("code-a! code-b!"),
            ),
            "payroll-summary": (
                "payroll totals over a period",
                lambda db, a: (payroll.payroll_summary(db, a.period_start, a.period_end), 0),
                PERIOD,
            ),
        },
    )


def _register_absence(group: SubParsers) -> None:
    actor = c.actor_from
    c.register_table(
        group,
        {
            "absence-report": (
                "report an absence case",
                lambda db, a: (
                    absence.report_absence(
                        db,
                        actor(a),
                        a.code,
                        a.staff,
                        a.kind,
                        a.starts,
                        a.ends,
                        a.scheduled_minutes,
                        a.reason,
                        a.leave_id,
                    ),
                    0,
                ),
                (
                    req("--code"),
                    req("--staff"),
                    req("--kind"),
                    req("--starts"),
                    req("--ends"),
                    int_arg("--scheduled-minutes", 0),
                    dft("--reason", ""),
                    ("--leave-id", {"type": int}),
                ),
            ),
            "absences": (
                "list absence cases",
                lambda db, a: (absence.list_absences(db, a.staff, a.status, a.kind, a.limit), 0),
                c.spec("staff status kind @limit"),
            ),
            "absence-show": (
                "show one absence case with costs",
                lambda db, a: (absence.get_absence(db, a.code), 0),
                c.spec("=code"),
            ),
            "absence-cover": (
                "record who covered an absence",
                lambda db, a: (absence.assign_cover(db, actor(a), a.code, a.staff, a.minutes), 0),
                ("code", req("--staff"), ("--minutes", {"type": int})),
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
                lambda db, a: (
                    absence_reports.absence_patterns(db, a.period_start, a.period_end),
                    0,
                ),
                PERIOD,
            ),
            "absence-costs": (
                "cost of absence by plant and role",
                lambda db, a: (absence_reports.absence_costs(db, a.period_start, a.period_end), 0),
                PERIOD,
            ),
            "cover-success": (
                "absence cover success rates",
                lambda db, a: (absence_reports.cover_success(db, a.period_start, a.period_end), 0),
                PERIOD,
            ),
            "absence-rate": (
                "lost minutes against contracted minutes",
                lambda db, a: (absence_reports.absence_rate(db, a.period_start, a.period_end), 0),
                PERIOD,
            ),
            "triggers": ("absence review triggers (exit 1 when any)", _triggers, PERIOD),
            "absence-overview": (
                "absence headline figures",
                lambda db, a: (
                    absence_reports.absence_overview(db, a.period_start, a.period_end),
                    0,
                ),
                PERIOD,
            ),
        },
    )


def register_leaves(group: SubParsers) -> None:
    _register_overtime(group)
    _register_payroll(group)
    _register_absence(group)
