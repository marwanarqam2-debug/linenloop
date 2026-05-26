"""Clinic operations leaves: quarantine, wearers, visits, charges.

Shares the ``clinic`` group registered in
:mod:`linenloop.cli.clinic`. Exit 1 is the negative answer: a
compliance evaluation that fails, an overview that is not ready.
Quarantine release, charge approval and settlement are
second-person acts, so the actor flag matters on those leaves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    clinic_charges,
    clinic_compliance,
    clinic_overview,
    clinic_quarantine,
    clinic_visits,
    clinic_wearers,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
qn = clinic_quarantine
wr = clinic_wearers
vs = clinic_visits
ch = clinic_charges
cp = clinic_compliance
ov = clinic_overview


def _compliance(db: Database, a: Args) -> Result:
    result = cp.evaluate_compliance(
        db, c.actor_from(a), a.code, a.site, a.checked_at, scope=a.scope
    )
    return result, 0 if result["verdict"] == "pass" else 1


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "quarantine-list": (
                "quarantine cases by status and site, soonest deadline first",
                call(qn.list_quarantines, "status", "site", "limit"),
                c.spec("status site @limit"),
            ),
            "quarantine-move": (
                "start decon, or clear/destroy a case (second person)",
                call(qn.move_quarantine, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on!"),
            ),
            "wearer-add": (
                "enrol a uniform wearer under a uniforms programme",
                call(
                    wr.add_wearer,
                    "code",
                    "programme",
                    "wearer",
                    "role",
                    "size",
                    "sets",
                    "cycle_days",
                    "last_exchange_on",
                    actor=True,
                ),
                c.spec(
                    "code! programme! wearer! role! size!",
                    "sets:int! cycle-days:int! last-exchange-on!",
                ),
            ),
            "wearer-list": (
                "uniform wearers by site and status",
                call(wr.list_wearers, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "wearer-move": (
                "suspend, return, retire or record a wearer's uniform exchange",
                call(wr.set_wearer_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "visit-add": (
                "schedule a care-at-home visit on a client home",
                call(
                    vs.add_visit,
                    "code",
                    "programme",
                    "unit",
                    "visit_on",
                    "carer",
                    actor=True,
                ),
                c.spec("code! programme! unit! visit-on! carer!"),
            ),
            "visit-list": (
                "care visits by programme and status",
                call(vs.list_visits, "programme", "status", "limit"),
                c.spec("programme status @limit"),
            ),
            "visit-move": (
                "complete (with its exchange), miss, cancel or reschedule a visit",
                call(
                    vs.move_visit,
                    "code",
                    "status",
                    actor=True,
                    kw={"exchange_code": "exchange"},
                ),
                c.spec("=code status! exchange:default="),
            ),
            "charge-run": (
                "bill a site's reconciled exchanges for a period",
                call(
                    ch.run_charges,
                    "code",
                    "site",
                    "period_start",
                    "period_end",
                    actor=True,
                    kw={"surcharge_bps": "surcharge_bps", "tax_bps": "tax_bps"},
                ),
                c.spec(
                    "code! site! @period",
                    "surcharge-bps:int=0 tax-bps:int=0",
                ),
            ),
            "charge-list": (
                "clinic charge runs by site and status",
                call(ch.list_charge_runs, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "charge-show": (
                "one charge run with its apportioned programme lines",
                call(ch.get_charge_run, "code"),
                c.spec("=code"),
            ),
            "charge-approve": (
                "approve a charge run (second person, after period end)",
                call(ch.approve_charge, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "charge-settle": (
                "settle an approved charge run with a settlement reference",
                call(ch.settle_charge, "code", "on", "settlement_ref", actor=True),
                c.spec("=code on! settlement-ref!"),
            ),
            "charge-void": (
                "void a charge run, releasing its exchanges",
                call(ch.void_charge, "code", "reason", actor=True),
                c.spec("=code reason!"),
            ),
            "compliance-evaluate": (
                "evaluate expiry, decon, par and uniform compliance (exit 1 on fail)",
                _compliance,
                c.spec("code! site! checked-at! scope:default=all"),
            ),
            "compliance-list": (
                "compliance checks by site and verdict",
                call(cp.list_compliance, "site", "verdict", "limit"),
                c.spec("site verdict @limit"),
            ),
            "compliance-show": (
                "one compliance check with its findings",
                call(cp.get_compliance, "code"),
                c.spec("=code"),
            ),
            "overview": (
                "clinic readiness digest (exit 1 when not ready)",
                call(ov.clinic_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
