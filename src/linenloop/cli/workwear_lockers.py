"""Workwear leaves: locker banks, assignments and collection rounds."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import locker_assignments, locker_banks, locker_reports, locker_rounds
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG
OPT_INT = {"type": int}


def _bank_add(db: Database, a: Args) -> Result:
    return locker_banks.add_bank(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.name,
        location=a.location or "",
    ), 0


def _locker_generate(db: Database, a: Args) -> Result:
    return locker_banks.generate_lockers(
        db,
        c.actor_from(a),
        a.bank,
        a.prefix,
        a.first_number,
        a.count,
        a.compartment_kind,
        a.capacity_pieces,
        width=a.width,
    ), 0


def _assign(db: Database, a: Args) -> Result:
    return locker_assignments.assign_locker(
        db,
        c.actor_from(a),
        a.code,
        a.locker,
        a.wearer,
        a.assigned_on,
        key_ref=a.key_ref or "",
    ), 0


def _round_create(db: Database, a: Args) -> Result:
    return locker_rounds.create_round(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.scheduled_on,
        collector_code=a.collector,
    ), 0


def _round_line(db: Database, a: Args) -> Result:
    return locker_rounds.add_round_line(
        db, c.actor_from(a), a.code, a.locker, a.kind, a.planned_pieces
    ), 0


def _round_line_complete(db: Database, a: Args) -> Result:
    return locker_rounds.complete_round_line(
        db,
        c.actor_from(a),
        a.code,
        a.locker,
        a.kind,
        actual_pieces=a.actual_pieces,
        skipped_reason=a.skipped_reason or "",
    ), 0


def _occupancy(db: Database, a: Args) -> Result:
    if a.bank and (a.customer or a.site):
        raise ValidationError("pass --bank, or --customer and --site, not both")
    if a.bank:
        return locker_reports.bank_occupancy(db, a.bank), 0
    if a.customer and a.site:
        return locker_reports.site_occupancy(db, a.customer, a.site), 0
    raise ValidationError("pass --bank, or --customer and --site")


def register(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "bank-add": (
                "add a locker bank at a site",
                _bank_add,
                (req("--code"), req("--customer"), req("--site"), req("--name"), "--location"),
            ),
            "locker-generate": (
                "generate a run of lockers in a bank",
                _locker_generate,
                (
                    req("--bank"),
                    req("--prefix"),
                    int_arg("--first-number"),
                    int_arg("--count"),
                    req("--compartment-kind"),
                    int_arg("--capacity-pieces"),
                    int_arg("--width", 2),
                ),
            ),
            "locker-list": (
                "list lockers",
                lambda db, a: (
                    locker_banks.list_lockers(db, a.bank, a.status, a.compartment_kind, a.limit),
                    0,
                ),
                ("--bank", "--status", "--compartment-kind", LIMIT),
            ),
            "locker-assign": (
                "assign a locker to a wearer",
                _assign,
                (
                    req("--code"),
                    req("--locker"),
                    req("--wearer"),
                    req("--assigned-on"),
                    "--key-ref",
                ),
            ),
            "locker-release": (
                "release a locker assignment",
                lambda db, a: (
                    locker_assignments.release_locker(db, c.actor_from(a), a.code, a.released_on),
                    0,
                ),
                ("code", req("--released-on")),
            ),
            "round-create": (
                "plan a locker collection round",
                _round_create,
                (
                    req("--code"),
                    req("--customer"),
                    req("--site"),
                    req("--scheduled-on"),
                    "--collector",
                ),
            ),
            "round-line": (
                "plan one locker visit on a round",
                _round_line,
                ("code", req("--locker"), req("--kind"), int_arg("--planned-pieces")),
            ),
            "round-line-complete": (
                "record actuals, or a skip reason, for one round line",
                _round_line_complete,
                (
                    "code",
                    req("--locker"),
                    req("--kind"),
                    ("--actual-pieces", OPT_INT),
                    "--skipped-reason",
                ),
            ),
            "round-complete": (
                "complete a settled collection round",
                lambda db, a: (
                    locker_rounds.set_round_status(
                        db, c.actor_from(a), a.code, "completed", completed_on=a.completed_on
                    ),
                    0,
                ),
                ("code", req("--completed-on")),
            ),
            "locker-occupancy": (
                "locker occupancy for a bank, or a whole site",
                _occupancy,
                ("--bank", "--customer", "--site"),
            ),
        },
    )
