"""People II command group: apprenticeships.

Ratios are basis points and durations whole minutes, named so
(``--off-job-target-bps``, ``--off-job-minutes``), because a
funding ratio must be reproducible exactly from the command
line. Exit 1 is the negative answer: a failed assessment, an
apprentice not yet completion-eligible. Dates decisions depend
on are explicit flags; nothing reads the clock. Wellbeing,
surveys, shift patterns, optimisation and overtime live in
:mod:`linenloop.cli.people2_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    people2_assessments,
    people2_cohorts,
    people2_mentors,
    people2_programmes,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.people2_ops import register_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pg, co, asm = people2_programmes, people2_cohorts, people2_assessments


def _assessment_add(db: Database, a: Args) -> Result:
    result = asm.add_assessment(
        db,
        c.actor_from(a),
        a.code,
        a.apprentice,
        a.milestone,
        a.assessed_on,
        a.assessor,
        a.score_bps,
    )
    return result, 0 if result["outcome"] == "pass" else 1


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "people2",
        "apprenticeships, wellbeing, shift patterns and fair overtime",
    )
    c.register_table(
        group,
        {
            "programme-add": (
                "define an apprenticeship programme",
                call(
                    pg.add_programme,
                    "code",
                    "name",
                    "trade",
                    "duration_weeks",
                    actor=True,
                    kw={
                        "level": "level",
                        "off_job_target_bps": "off_job_target_bps",
                        "mentor_ratio_max": "mentor_ratio_max",
                        "pass_mark_bps": "pass_mark_bps",
                    },
                ),
                c.spec(
                    "code! name! trade! duration-weeks:int!",
                    "level:int=2 off-job-target-bps:int=2000",
                    "mentor-ratio-max:int=4 pass-mark-bps:int=5000",
                ),
            ),
            "programme-list": (
                "apprenticeship programmes by status and trade",
                call(pg.list_programmes, "status", "trade", "limit"),
                c.spec("status trade @limit"),
            ),
            "programme-status": (
                "activate (weights must sum to 10000 bps) or close a programme",
                call(pg.set_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "milestone-add": (
                "add a weighted milestone to a draft programme",
                call(
                    pg.add_milestone,
                    "code",
                    "programme",
                    "name",
                    "sequence",
                    "due_week",
                    "weight_bps",
                    actor=True,
                    kw={"kind": "kind"},
                ),
                c.spec(
                    "code! programme! name! sequence:int! due-week:int!",
                    "weight-bps:int! kind:default=practical",
                ),
            ),
            "milestone-list": (
                "milestones of a programme in sequence order",
                call(pg.list_milestones, "programme", "limit"),
                c.spec("=programme @limit"),
            ),
            "cohort-add": (
                "open a cohort intake of an active programme",
                call(
                    co.add_cohort,
                    "code",
                    "programme",
                    "name",
                    "starts_on",
                    "ends_on",
                    "capacity",
                    actor=True,
                ),
                c.spec("code! programme! name! starts-on! ends-on! capacity:int!"),
            ),
            "cohort-status": (
                "move a cohort planned, recruiting, running, completed",
                call(co.set_cohort_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "mentor-add": (
                "register a qualified mentor with a mentee cap",
                call(
                    people2_mentors.add_mentor,
                    "code",
                    "worker",
                    "name",
                    "trade",
                    "qualified_on",
                    actor=True,
                    kw={"max_mentees": "max_mentees"},
                ),
                c.spec(
                    "code! worker! name! trade! qualified-on!",
                    "max-mentees:int=4",
                ),
            ),
            "mentor-status": (
                "suspend, reinstate or retire a mentor",
                call(people2_mentors.set_mentor_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "apprentice-enrol": (
                "enrol an apprentice into a recruiting cohort",
                call(
                    co.enrol_apprentice,
                    "code",
                    "cohort",
                    "worker",
                    "started_on",
                    actor=True,
                    kw={"mentor_code": "mentor"},
                ),
                c.spec("code! cohort! worker! started-on! mentor:default="),
            ),
            "apprentice-list": (
                "apprentices by cohort and status",
                call(co.list_apprentices, "cohort", "status", "limit"),
                c.spec("cohort status @limit"),
            ),
            "mentor-assign": (
                "assign a mentor (trade, cap and ratio checked)",
                call(co.assign_mentor, "code", "mentor", actor=True),
                c.spec("=code mentor!"),
            ),
            "apprentice-hours": (
                "log off-the-job and on-the-job training minutes",
                call(co.log_hours, "code", "off_job_minutes", "on_job_minutes", actor=True),
                c.spec("=code off-job-minutes:int! on-job-minutes:int!"),
            ),
            "assessment-add": (
                "assess a milestone (exit 1 on a fail; never the mentor)",
                _assessment_add,
                c.spec(
                    "code! apprentice! milestone! assessed-on! assessor!",
                    "score-bps:int!",
                ),
            ),
            "apprentice-progress": (
                "weighted progress and completion eligibility (exit 1 if not)",
                call(asm.apprentice_progress, "code", negative_unless_key="completion_eligible"),
                c.spec("=code"),
            ),
            "apprentice-status": (
                "break, withdraw or complete an apprentice (guarded)",
                call(asm.set_apprentice_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "cohort-report": (
                "cohort fill, completion and mean progress",
                call(asm.cohort_report, "code"),
                c.spec("=code"),
            ),
        },
    )
    register_ops(group)
