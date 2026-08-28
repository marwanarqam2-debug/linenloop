"""Attire operations leaves: deposits to the overview.

Shares the ``attire`` group registered in
:mod:`linenloop.cli.attire`. Exit 1 is the negative answer: a
cleaning queue with unfinished work, a settlement leaving extra
due uncollected, and an overview that is not ready. Damage
approval above the threshold is a second-person act, so the actor
flag matters there. Money flags are decimal amounts parsed exactly
to integer cents; measurements are centimetres and shoe size in
tenths, so no float touches a size profile.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    attire_alterations,
    attire_cleaning,
    attire_damage,
    attire_deposits,
    attire_fittings,
    attire_overview,
    attire_reports,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
dp, dm, ft = attire_deposits, attire_damage, attire_fittings
al, cl, rp, ov = attire_alterations, attire_cleaning, attire_reports, attire_overview


def _settle(db: Database, a: Args) -> Result:
    result = dp.settle_booking(db, c.actor_from(a), a.code, a.on)
    return result, 1 if int(result["extra_due_cents"]) > 0 else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "deposit-hold": (
                "hold the exact deposit due for a reserved booking",
                call(dp.hold_deposit, "booking", "amount", "on", actor=True, money=("amount",)),
                c.spec("booking! amount! on!"),
            ),
            "deposit-ledger": (
                "deposit entries, totals and derived balance",
                call(dp.deposit_ledger, "booking"),
                c.spec("booking!"),
            ),
            "deposit-settle": (
                "settle a returned hire (exit 1 when extra is due)",
                _settle,
                c.spec("=code on!"),
            ),
            "booking-no-show": (
                "mark a confirmed hire a no-show, forfeiting a stated sum",
                call(dp.no_show_booking, "code", "on", "forfeit", actor=True, money=("forfeit",)),
                c.spec("=code on! forfeit!"),
            ),
            "damage-add": (
                "assess graded damage on a dispatched or returned hire",
                call(
                    dm.add_damage,
                    "code",
                    "booking",
                    "garment",
                    "grade",
                    "assessed_on",
                    actor=True,
                    kw={"note": "note"},
                ),
                c.spec(
                    "code! booking! garment! grade! assessed-on!",
                    "note:default=",
                ),
            ),
            "damage-approve": (
                "approve a damage charge (second person when large)",
                call(dm.approve_damage, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "damage-reject": (
                "reject a damage assessment with a reason",
                call(dm.reject_damage, "code", "on", "reason", actor=True),
                c.spec("=code on! reason!"),
            ),
            "wearer-add": (
                "register a wearer with a size profile in centimetres",
                call(
                    ft.add_wearer,
                    "code",
                    "name",
                    actor=True,
                    kw={
                        "employer": "employer",
                        "chest_cm": "chest_cm",
                        "waist_cm": "waist_cm",
                        "inseam_cm": "inseam_cm",
                        "shoe_size_x10": "shoe_size_x10",
                        "preferred_fit": "fit",
                    },
                ),
                c.spec(
                    "code! name! employer:default= chest-cm:int=0",
                    "waist-cm:int=0 inseam-cm:int=0 shoe-size-x10:int=0",
                    "fit:default=regular",
                ),
            ),
            "wearer-show": (
                "one wearer with profile, fittings and alterations",
                call(ft.wearer_detail, "code"),
                c.spec("=code"),
            ),
            "fitting-add": (
                "book one fitter slot for a wearer",
                call(
                    ft.add_fitting,
                    "code",
                    "wearer",
                    "fitter",
                    "kind",
                    "on_date",
                    "slot",
                    actor=True,
                ),
                c.spec("code! wearer! fitter! kind! on-date! slot!"),
            ),
            "fitting-list": (
                "fittings by status, fitter and date",
                call(ft.list_fittings, "status", "fitter", "on_date", "limit"),
                c.spec("status fitter on-date @limit"),
            ),
            "fitting-move": (
                "complete, no-show or cancel a fitting, dated",
                call(
                    ft.move_fitting,
                    "code",
                    "status",
                    actor=True,
                    kw={
                        "on": "on",
                        "outcome": "outcome",
                        "chest_cm": "chest_cm",
                        "waist_cm": "waist_cm",
                        "inseam_cm": "inseam_cm",
                        "shoe_size_x10": "shoe_size_x10",
                    },
                ),
                c.spec(
                    "=code status! on:default= outcome:default=",
                    "chest-cm:int=0 waist-cm:int=0 inseam-cm:int=0",
                    "shoe-size-x10:int=0",
                ),
            ),
            "alteration-add": (
                "open a tailoring order with exact charge and due date",
                call(
                    al.add_alteration,
                    "code",
                    "wearer",
                    "kind",
                    "charge",
                    "tailor",
                    "requested_on",
                    "due_on",
                    actor=True,
                    money=("charge",),
                    kw={"garment_code": "garment"},
                ),
                c.spec(
                    "code! wearer! kind! charge! tailor!",
                    "requested-on! due-on! garment:default=",
                ),
            ),
            "alteration-move": (
                "work a tailoring order forward with dated stamps",
                call(al.move_alteration, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "cleaning-queue": (
                "unfinished cleaning, overdue first (exit 1 when any)",
                call(cl.cleaning_queue, "as_of", negative_rows=True),
                c.spec("as-of!"),
            ),
            "cleaning-move": (
                "start, finish or fail a cleaning job at exact cost",
                call(
                    cl.move_cleaning,
                    "code",
                    "status",
                    actor=True,
                    money_kw={"cost_cents": ("cost", "cleaning cost")},
                    kw={"on": "on"},
                ),
                c.spec("=code status! on:default= cost:default=0"),
            ),
            "report-utilisation": (
                "hire days, revenue and utilisation by garment or category",
                call(rp.utilisation_report, "period_start", "period_end", "group_by"),
                c.spec("@period group-by:default=category"),
            ),
            "report-revenue": (
                "period revenue, charges, deposits and credits digest",
                call(rp.revenue_report, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "overview": (
                "attire readiness digest (exit 1 when not ready)",
                call(ov.attire_overview, "as_of", "window_days", negative_unless_key="ready"),
                c.spec("as-of! window-days:int=7"),
            ),
        },
    )
