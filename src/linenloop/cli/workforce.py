"""Workforce command group: skills matrix and shift bidding.

Exit-1 negatives: gap and person-gap reports with gaps, expiring
skills inside the window, awards that leave headcount unfilled, and
the dashboard when it carries warnings. Everything else that answers
exits 0; unusable input exits 2 via the domain. Overtime, payroll
and absence leaves live in :mod:`linenloop.cli.workforce_ops`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from linenloop import shift_awards as awards
from linenloop import shift_bidding as bidding
from linenloop import skills_gaps as gaps
from linenloop import skills_matrix as skills
from linenloop import workforce_reports as reports
from linenloop.cli import common as c
from linenloop.cli import workforce_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _negative(rows: Sequence[object]) -> Result:
    return rows, 1 if rows else 0


def _gaps(db: Database, a: Args) -> Result:
    rows = gaps.gap_report(db, a.as_of, a.role, a.plant)
    return rows, 1 if any(row["state"] == "gap" for row in rows) else 0


def _award(db: Database, a: Args) -> Result:
    result = awards.award_open_shift(db, c.actor_from(a), a.code)
    return result, 1 if int(result["unfilled"]) else 0


def _readiness(db: Database, a: Args) -> Result:
    rows = reports.readiness_report(db, a.as_of, a.plant)
    return rows, 1 if any(int(row["gaps"]) for row in rows) else 0


def _risks(db: Database, a: Args) -> Result:
    result = reports.workforce_risks(db, a.as_of, a.period_start, a.period_end)
    return result, 1 if int(result["risk_count"]) else 0


def _dashboard(db: Database, a: Args) -> Result:
    result = reports.workforce_dashboard(db, a.as_of, a.period_start, a.period_end)
    return result, 1 if int(result["warnings"]) else 0


def _register_skills(group: SubParsers) -> None:
    actor = c.actor_from
    c.register_table(
        group,
        {
            "skill-add": (
                "add a workforce skill",
                lambda db, a: (
                    skills.add_skill(db, actor(a), a.code, a.name, a.category, a.description),
                    0,
                ),
                (
                    req("--code"),
                    req("--name"),
                    dft("--category", "other"),
                    dft("--description", ""),
                ),
            ),
            "skills": (
                "list workforce skills",
                lambda db, a: (skills.list_skills(db, a.status, a.category, a.limit), 0),
                ("--status", "--category", c.LIMIT_ARG),
            ),
            "skill-show": (
                "show one skill",
                lambda db, a: (skills.get_skill(db, a.code), 0),
                ("code",),
            ),
            "skill-retire": ("retire a skill", c.code_handler(skills.retire_skill), ("code",)),
            "assess": (
                "assess a staff member's skill level",
                lambda db, a: (
                    skills.assess_skill(
                        db,
                        actor(a),
                        a.staff,
                        a.skill,
                        a.level,
                        a.on,
                        a.expires,
                        a.assessor,
                        a.evidence,
                    ),
                    0,
                ),
                (
                    req("--staff"),
                    req("--skill"),
                    int_arg("--level"),
                    req("--on"),
                    "--expires",
                    dft("--assessor", ""),
                    dft("--evidence", ""),
                ),
            ),
            "assessments": (
                "list skill assessments",
                lambda db, a: (skills.list_assessments(db, a.staff, a.skill, a.limit), 0),
                ("--staff", "--skill", c.LIMIT_ARG),
            ),
            "requirement-add": (
                "add a role/plant skill requirement",
                lambda db, a: (
                    skills.add_requirement(
                        db,
                        actor(a),
                        a.code,
                        a.skill,
                        a.role,
                        a.min_level,
                        a.effective_from,
                        a.plant,
                        a.min_holders,
                        a.effective_to,
                    ),
                    0,
                ),
                (
                    req("--code"),
                    req("--skill"),
                    req("--role"),
                    int_arg("--min-level"),
                    req("--effective-from"),
                    "--plant",
                    int_arg("--min-holders", 1),
                    "--effective-to",
                ),
            ),
            "requirements": (
                "list skill requirements",
                lambda db, a: (skills.list_requirements(db, a.role, a.plant, a.status, a.limit), 0),
                ("--role", "--plant", "--status", c.LIMIT_ARG),
            ),
            "requirement-show": (
                "show one requirement",
                lambda db, a: (skills.get_requirement(db, a.code), 0),
                ("code",),
            ),
            "requirement-retire": (
                "retire a requirement",
                c.code_handler(skills.retire_requirement),
                ("code",),
            ),
            "gaps": (
                "required-vs-held gap report (exit 1 on gaps)",
                _gaps,
                (req("--as-of"), "--role", "--plant"),
            ),
            "person-gaps": (
                "people below a requirement (exit 1 when any)",
                lambda db, a: _negative(gaps.person_gaps(db, a.as_of, a.role, a.plant)),
                (req("--as-of"), "--role", "--plant"),
            ),
            "matrix": (
                "one person's skills matrix",
                lambda db, a: (gaps.staff_matrix(db, a.staff, a.as_of), 0),
                (req("--staff"), req("--as-of")),
            ),
            "expiring-skills": (
                "skill assessments expiring soon (exit 1 when any)",
                lambda db, a: _negative(gaps.expiring_skills(db, a.as_of, a.within_days)),
                (req("--as-of"), int_arg("--within-days", 60)),
            ),
            "matrix-summary": (
                "skills matrix headline counts",
                lambda db, a: (gaps.matrix_summary(db, a.as_of), 0),
                (req("--as-of"),),
            ),
        },
    )


def _register_bidding(group: SubParsers) -> None:
    actor = c.actor_from
    c.register_table(
        group,
        {
            "shift-post": (
                "post an open shift for bidding",
                lambda db, a: (
                    bidding.post_open_shift(
                        db,
                        actor(a),
                        a.code,
                        a.role,
                        a.starts,
                        a.ends,
                        a.plant,
                        a.break_minutes,
                        a.headcount,
                        a.skill,
                        a.min_level,
                        a.policy,
                        a.bidding_closes,
                        a.absence,
                        a.notes,
                    ),
                    0,
                ),
                (
                    req("--code"),
                    req("--role"),
                    req("--starts"),
                    req("--ends"),
                    "--plant",
                    int_arg("--break-minutes", 30),
                    int_arg("--headcount", 1),
                    "--skill",
                    int_arg("--min-level", 1),
                    dft("--policy", "fairness"),
                    "--bidding-closes",
                    "--absence",
                    dft("--notes", ""),
                ),
            ),
            "shifts": (
                "list open shifts",
                lambda db, a: (bidding.list_open_shifts(db, a.status, a.plant, a.role, a.limit), 0),
                ("--status", "--plant", "--role", c.LIMIT_ARG),
            ),
            "shift-show": (
                "show one open shift",
                lambda db, a: (bidding.get_open_shift(db, a.code), 0),
                ("code",),
            ),
            "shift-cancel": (
                "cancel an open shift",
                c.code_handler(bidding.cancel_open_shift),
                ("code",),
            ),
            "bid": (
                "bid on an open shift",
                lambda db, a: (bidding.place_bid(db, actor(a), a.shift, a.staff, a.preference), 0),
                (req("--shift"), req("--staff"), int_arg("--preference", 1)),
            ),
            "bids": (
                "list shift bids",
                lambda db, a: (bidding.list_bids(db, a.shift, a.staff, a.status, a.limit), 0),
                ("--shift", "--staff", "--status", c.LIMIT_ARG),
            ),
            "bid-withdraw": (
                "withdraw a bid",
                lambda db, a: (bidding.withdraw_bid(db, actor(a), a.shift, a.staff), 0),
                (req("--shift"), req("--staff")),
            ),
            "award-preview": (
                "preview award ranking without writing",
                lambda db, a: (awards.preview_award(db, a.code), 0),
                ("code",),
            ),
            "award": ("award an open shift (exit 1 when headcount unfilled)", _award, ("code",)),
            "awards": (
                "list shift awards",
                lambda db, a: (awards.list_awards(db, a.staff, a.shift, a.limit), 0),
                ("--staff", "--shift", c.LIMIT_ARG),
            ),
            "bidding-summary": (
                "open work and fill rate",
                lambda db, a: (awards.bidding_summary(db), 0),
                (),
            ),
        },
    )


def _register_reports(group: SubParsers) -> None:
    period = c.PERIOD_ARGS
    c.register_table(
        group,
        {
            "fairness": (
                "bid/award fairness per person",
                lambda db, a: (reports.fairness_report(db, a.period_start, a.period_end), 0),
                period,
            ),
            "fairness-summary": (
                "award spread and Gini",
                lambda db, a: (reports.fairness_summary(db, a.period_start, a.period_end), 0),
                period,
            ),
            "readiness": (
                "skill readiness by role (exit 1 on gaps)",
                _readiness,
                (req("--as-of"), "--plant"),
            ),
            "dashboard": (
                "workforce one-screen summary (exit 1 on warnings)",
                _dashboard,
                (req("--as-of"), *period),
            ),
            "succession": (
                "requirements one resignation from a gap (exit 1 when any)",
                lambda db, a: _negative(reports.succession_risks(db, a.as_of)),
                (req("--as-of"),),
            ),
            "coverage": (
                "skill coverage by plant",
                lambda db, a: (reports.coverage_by_plant(db, a.as_of), 0),
                (req("--as-of"),),
            ),
            "bid-demand": (
                "open shifts with eligible-bidder outlook",
                lambda db, a: (reports.bid_demand(db), 0),
                (),
            ),
            "demand-by-role": (
                "open headcount and bids by role",
                lambda db, a: (reports.demand_by_role(db), 0),
                (),
            ),
            "gap-plan": (
                "who to upskill first per gap (exit 1 when any)",
                lambda db, a: _negative(reports.gap_closure_plan(db, a.as_of)),
                (req("--as-of"),),
            ),
            "risks": (
                "succession, absence triggers, at-risk shifts (exit 1 when any)",
                _risks,
                (req("--as-of"), *period),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups, "workforce", "skills matrix, shift bidding, overtime, payroll prep, absence"
    )
    _register_skills(group)
    _register_bidding(group)
    workforce_ops.register_leaves(group)
    _register_reports(group)
