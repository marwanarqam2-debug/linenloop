"""Healthcare operations leaves: theatre procedures and cases.

Conflicts (double-booked theatres, pack shortfalls) are typed
errors and exit 2; leaves that answer exit 0."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    case_allocation,
    theatre_cases,
    theatre_procedures,
    theatre_scheduling,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flg = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


def _codes(text: str | None) -> list[str]:
    if not text:
        return []
    codes = [part.strip() for part in text.split(",")]
    if any(not code for code in codes):
        raise ValidationError(f"pack codes look like PACK-1,PACK-2: {text!r}")
    return codes


def _case_schedule(db: Database, a: Args) -> Result:
    return theatre_scheduling.schedule_case(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.procedure,
        a.scheduled_at,
        a.theatre,
        a.case_ref,
        urgency=a.urgency,
        estimated_minutes=a.estimated_minutes,
    ), 0


def _case_complete(db: Database, a: Args) -> Result:
    return theatre_cases.complete_case(
        db,
        c.actor_from(a),
        a.code,
        a.completed_at,
        unopened_disposition=a.unopened,
        wasted_pack_codes=_codes(a.wasted),
    ), 0


def _register_procedures(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "procedure-create": (
                "declare a theatre procedure type",
                lambda db, a: (
                    theatre_procedures.create_procedure(
                        db, c.actor_from(a), a.code, a.name, a.specialty, a.duration, a.turnover
                    ),
                    0,
                ),
                (
                    req("--code"),
                    req("--name"),
                    req("--specialty"),
                    int_arg("--duration"),
                    int_arg("--turnover"),
                ),
            ),
            "procedure-line": (
                "set a procedure pack-list line",
                lambda db, a: (
                    theatre_procedures.set_procedure_pack_line(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.pack_type,
                        a.quantity,
                        mandatory=not a.optional,
                    ),
                    0,
                ),
                ("code", req("--pack-type"), int_arg("--quantity"), flg("--optional")),
            ),
            "procedure-list": (
                "list procedure types and pack lists",
                lambda db, a: (
                    theatre_procedures.list_procedures(db, a.specialty, a.status, a.limit),
                    0,
                ),
                ("--specialty", "--status", LIMIT),
            ),
            "procedure-status": (
                "move a procedure to a status",
                lambda db, a: (
                    theatre_procedures.set_procedure_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                ("code", req("--status")),
            ),
        },
    )


def _register_cases(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "case-schedule": (
                "book a theatre case",
                _case_schedule,
                (
                    req("--code"),
                    req("--customer"),
                    req("--site"),
                    req("--procedure"),
                    req("--scheduled-at"),
                    req("--theatre"),
                    req("--case-ref"),
                    dft("--urgency", "elective"),
                    ("--estimated-minutes", {"type": int}),
                ),
            ),
            "case-list": (
                "list theatre cases",
                lambda db, a: (
                    theatre_scheduling.list_cases(db, a.customer, a.status, a.procedure, a.limit),
                    0,
                ),
                ("--customer", "--status", "--procedure", LIMIT),
            ),
            "case-show": (
                "show a case and its pack allocations",
                lambda db, a: (
                    {
                        **theatre_scheduling.get_case(db, a.code),
                        "allocations": theatre_scheduling.list_case_allocations(db, a.code),
                    },
                    0,
                ),
                ("code",),
            ),
            "case-allocate": (
                "allocate FEFO sterile packs to a case",
                lambda db, a: (
                    case_allocation.allocate_case_packs(
                        db, c.actor_from(a), a.code, a.at, include_optional=a.include_optional
                    ),
                    0,
                ),
                ("code", req("--at"), flg("--include-optional")),
            ),
            "case-start": (
                "start a case and issue its packs",
                lambda db, a: (
                    theatre_cases.start_case(db, c.actor_from(a), a.code, a.started_at),
                    0,
                ),
                ("code", req("--started-at")),
            ),
            "case-open-pack": (
                "open an allocated pack in theatre",
                lambda db, a: (
                    theatre_cases.open_case_pack(db, c.actor_from(a), a.code, a.pack, a.opened_at),
                    0,
                ),
                ("code", req("--pack"), req("--opened-at")),
            ),
            "case-complete": (
                "complete a case and price consumption",
                _case_complete,
                ("code", req("--completed-at"), dft("--unopened", "sterile"), "--wasted"),
            ),
            "case-cancel": (
                "cancel a case and release its packs",
                lambda db, a: (
                    theatre_scheduling.cancel_case(db, c.actor_from(a), a.code, a.reason, a.at),
                    0,
                ),
                ("code", req("--reason"), req("--at")),
            ),
        },
    )


def register(group: SubParsers) -> None:
    _register_procedures(group)
    _register_cases(group)
