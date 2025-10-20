"""Capital operations leaves: facilities, covenants, packs.

Shares the ``capital`` group registered in
:mod:`linenloop.cli.capital`. Exit 1 is the negative answer: a
covenant test that fails, an overview with an unwaived breach or
a stranded draft pack.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import capital_covenants, capital_facilities, capital_overview, capital_packs
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
fc, cv, pk, ov = capital_facilities, capital_covenants, capital_packs, capital_overview


def _covenant_test(db: Database, a: Args) -> Result:
    result = cv.record_test(
        db,
        c.actor_from(a),
        a.code,
        a.covenant,
        a.period_end,
        a.numerator_cents,
        a.denominator_cents,
        a.tested_on,
    )
    return result, 1 if result["result"] == "fail" else 0


def _pack_line(db: Database, a: Args) -> Result:
    result = pk.add_pack_line(
        db,
        c.actor_from(a),
        a.pack,
        a.kind,
        a.customer,
        a.invoice,
        a.amount_cents,
        due_on=a.due_on or "",
    )
    return result, 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "facility-add": (
                "draft a borrowing facility",
                call(
                    fc.add_facility,
                    "code",
                    "name",
                    "lender",
                    "kind",
                    "limit_cents",
                    "starts_on",
                    "matures_on",
                    actor=True,
                    kw={"margin_bps": "margin_bps"},
                ),
                c.spec(
                    "code! name! lender! kind! limit-cents:int!",
                    "starts-on! matures-on! margin-bps:int=0",
                ),
            ),
            "facility-list": (
                "borrowing facilities with utilisation",
                call(fc.list_facilities, "status", "limit"),
                c.spec("status @limit"),
            ),
            "facility-move": (
                "activate, draw, repay or cancel a facility",
                call(
                    fc.move_facility,
                    "code",
                    "kind",
                    actor=True,
                    kw={"amount_cents": "amount_cents", "on": "on"},
                ),
                c.spec("=code kind! amount-cents:int=0 on"),
            ),
            "covenant-add": (
                "write a ratio covenant into a facility (threshold in bps)",
                call(
                    fc.add_covenant,
                    "code",
                    "facility",
                    "name",
                    "metric",
                    "comparator",
                    "threshold_bps",
                    actor=True,
                ),
                c.spec(
                    "code! facility! name! metric! comparator!",
                    "threshold-bps:int!",
                ),
            ),
            "covenant-list": (
                "covenants with their latest test result",
                call(fc.list_covenants, "facility", "limit"),
                c.spec("facility @limit"),
            ),
            "covenant-test": (
                "record a periodic covenant test (exit 1 on breach)",
                _covenant_test,
                c.spec(
                    "code! covenant! period-end! numerator-cents:int!",
                    "denominator-cents:int! tested-on!",
                ),
            ),
            "test-list": (
                "covenant tests by covenant and result",
                call(cv.list_tests, "covenant", "result", "limit"),
                c.spec("covenant result @limit"),
            ),
            "waiver-request": (
                "request a waiver for a recorded covenant breach",
                call(
                    cv.request_waiver,
                    "code",
                    "test",
                    "reason",
                    "requested_on",
                    "expires_on",
                    actor=True,
                ),
                c.spec("code! test! reason! requested-on! expires-on!"),
            ),
            "waiver-decide": (
                "approve or reject a waiver (second person)",
                call(cv.decide_waiver, "code", "decision", "on", actor=True),
                c.spec("=code decision! on!"),
            ),
            "pack-create": (
                "draft an investor reporting pack for a period",
                call(
                    pk.create_pack,
                    "code",
                    "name",
                    "period_start",
                    "period_end",
                    "as_of",
                    actor=True,
                ),
                c.spec("code! name! @period as-of!"),
            ),
            "pack-line-add": (
                "add a revenue or receivable line to a draft pack",
                _pack_line,
                c.spec(
                    "pack! kind! customer! invoice! amount-cents:int! due-on",
                ),
            ),
            "pack-finalise": (
                "finalise a pack: ageing, concentration, covenant status",
                call(pk.finalise_pack, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "pack-show": (
                "one investor pack with lines and concentration",
                call(pk.get_pack, "code"),
                c.spec("=code"),
            ),
            "overview": (
                "capital readiness digest (exit 1 on unwaived breach)",
                call(ov.capital_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
