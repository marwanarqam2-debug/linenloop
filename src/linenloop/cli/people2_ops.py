"""People II operations leaves: wellbeing, surveys, absence.

Pattern, optimisation, overtime and overview leaves live in
:mod:`linenloop.cli.people2_ops_work`, registered after these so
leaf order is unchanged.

Shares the ``people2`` group registered in
:mod:`linenloop.cli.people2`. Exit 1 is the negative answer: a
survey mean below half scale, an absence linkage with too little
data or participants absenting more, a pattern breaking its
rules, an optimisation run with no feasible pattern, an overview
that is not ready. Money flags are integer cents; pattern slots
are ``E,L,N,R`` codes with optional ``kind:start:duration``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    people2_absence,
    people2_survey_responses,
    people2_surveys,
    people2_wellbeing,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.people2_ops_work import register_work
from linenloop.db import Database
from linenloop.people2_common import parse_int_list

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
wb, sv, ab = people2_wellbeing, people2_surveys, people2_absence
sr = people2_survey_responses


def _participation(db: Database, a: Args) -> Result:
    result = wb.record_participation(
        db,
        c.actor_from(a),
        a.initiative,
        a.worker,
        attended=not a.absent,
        minutes=a.minutes,
    )
    return result, 0


def _question(db: Database, a: Args) -> Result:
    result = sv.add_question(
        db,
        c.actor_from(a),
        a.survey,
        a.sequence,
        a.dimension,
        a.prompt,
        reverse_scored=a.reverse,
        weight=a.weight,
    )
    return result, 0


def _response(db: Database, a: Args) -> Result:
    result = sr.add_response(
        db,
        c.actor_from(a),
        a.survey,
        a.worker,
        a.submitted_on,
        parse_int_list(a.answers, "answers"),
    )
    return result, 0


def _survey_close(db: Database, a: Args) -> Result:
    result = sr.close_survey(db, c.actor_from(a), a.code, a.on)
    return result, 0 if int(result["mean_bps"]) >= 5000 else 1


def _linkage(db: Database, a: Args) -> Result:
    result = ab.absence_linkage(db, a.programme, a.period_start, a.period_end)
    negative = not result["sufficient"] or int(result["absence_rate_difference_bps"]) < 0
    return result, 1 if negative else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "wellbeing-add": (
                "define a budgeted wellbeing programme",
                call(
                    wb.add_wellbeing_programme,
                    "code",
                    "name",
                    "kind",
                    "starts_on",
                    "ends_on",
                    actor=True,
                    kw={
                        "budget_cents": "budget_cents",
                        "target_participants": "target_participants",
                    },
                ),
                c.spec(
                    "code! name! kind! starts-on! ends-on!",
                    "budget-cents:int=0 target-participants:int=0",
                ),
            ),
            "wellbeing-status": (
                "activate, complete or cancel a wellbeing programme",
                call(wb.set_wellbeing_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "wellbeing-summary": (
                "participants, spend and target reach of a programme",
                call(wb.wellbeing_summary, "code"),
                c.spec("=code"),
            ),
            "initiative-add": (
                "schedule an initiative inside programme dates and budget",
                call(
                    wb.add_initiative,
                    "code",
                    "programme",
                    "name",
                    "kind",
                    "scheduled_on",
                    "capacity",
                    actor=True,
                    kw={"cost_cents": "cost_cents"},
                ),
                c.spec(
                    "code! programme! name! kind! scheduled-on! capacity:int!",
                    "cost-cents:int=0",
                ),
            ),
            "participation-add": (
                "record attendance (or --absent) at an initiative",
                _participation,
                c.spec("initiative! worker! minutes:int=0 absent:flag"),
            ),
            "survey-add": (
                "define a wellbeing survey on a fixed scale",
                call(
                    sv.add_survey,
                    "code",
                    "name",
                    "opens_on",
                    "closes_on",
                    actor=True,
                    kw={"programme_code": "programme", "scale_max": "scale_max"},
                ),
                c.spec(
                    "code! name! opens-on! closes-on!",
                    "programme:default= scale-max:int=5",
                ),
            ),
            "survey-question-add": (
                "add a weighted, dimensioned question to a draft survey",
                _question,
                c.spec(
                    "survey! sequence:int! dimension! prompt!",
                    "reverse:flag weight:int=1",
                ),
            ),
            "survey-open": (
                "open a survey for responses",
                call(sv.set_survey_status, "code", "status", actor=True),
                c.spec("=code status:default=open"),
            ),
            "survey-response-add": (
                "record one worker's answers, comma-separated in order",
                _response,
                c.spec("survey! worker! submitted-on! answers!"),
            ),
            "survey-close": (
                "close and score a survey (second person; exit 1 below half)",
                _survey_close,
                c.spec("=code on!"),
            ),
            "absence-add": (
                "record a worker's absence snapshot for a period",
                call(
                    ab.add_absence_snapshot,
                    "code",
                    "worker",
                    "period_start",
                    "period_end",
                    "scheduled_days",
                    actor=True,
                    kw={"absence_days": "absence_days", "absence_spells": "absence_spells"},
                ),
                c.spec(
                    "code! worker! @period scheduled-days:int!",
                    "absence-days:int=0 absence-spells:int=0",
                ),
            ),
            "absence-linkage": (
                "participant vs non-participant absence rates (exit 1 if worse)",
                _linkage,
                c.spec("programme! @period"),
            ),
        },
    )
    register_work(group)
