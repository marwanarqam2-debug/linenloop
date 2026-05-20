"""Stay operations leaves: changeovers, terms, claims, charges.

Shares the ``stay`` group registered in
:mod:`linenloop.cli.stay`. Exit 1 is the negative answer: a
changeover completed short of par, an overview that is not
ready. Claim decisions, charge-run posting and peak-plan
approval are second-person acts, so the actor flag matters on
those leaves. Money is entered as decimal strings and parsed
exactly to integer cents; the shared pool on a charge run is
apportioned over active units by sleeps, largest remainder
first, so the lines sum to the pool to the cent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    stay_changeovers,
    stay_charges,
    stay_claims,
    stay_overview,
    stay_peak,
    stay_terms,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ch = stay_changeovers
tm = stay_terms
cl = stay_claims
cr = stay_charges
pp = stay_peak
ov = stay_overview


def _complete(db: Database, a: Args) -> Result:
    result = ch.complete_changeover(db, c.actor_from(a), a.code, a.actual_sets, a.on)
    return result, 1 if result["shortfall_sets"] else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "changeover-add": (
                "schedule a linen changeover at exact par, peak-quoted",
                call(
                    ch.add_changeover,
                    "code",
                    "unit",
                    "pack",
                    "on",
                    "window_start",
                    "window_end",
                    "crew",
                    actor=True,
                    kw={"kind": "kind", "booking_code": "booking"},
                ),
                c.spec(
                    "code! unit! pack! on! window-start! window-end! crew!",
                    "kind:default=turnover booking:default=",
                ),
            ),
            "changeover-list": (
                "changeovers by unit, status and crew",
                call(ch.list_changeovers, "unit", "status", "crew", "limit"),
                c.spec("unit status crew @limit"),
            ),
            "changeover-complete": (
                "complete a changeover (exit 1 when short of par)",
                _complete,
                c.spec("=code actual-sets:int! on!"),
            ),
            "changeover-status": (
                "start, cancel or mark a changeover missed",
                call(ch.set_changeover_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "term-add": (
                "draft a whole-week student term contract",
                call(
                    tm.add_term_contract,
                    "code",
                    "unit",
                    "resident",
                    "starts",
                    "ends",
                    "weekly_charge",
                    actor=True,
                    money=("weekly_charge",),
                    kw={"guarantor_ref": "guarantor"},
                    money_kw={"deposit_cents": ("deposit", "deposit")},
                ),
                c.spec(
                    "code! unit! resident! starts! ends! weekly-charge!",
                    "deposit:default=0 guarantor:default=",
                ),
            ),
            "term-list": (
                "term contracts by unit and status",
                call(tm.list_term_contracts, "unit", "status", "limit"),
                c.spec("unit status @limit"),
            ),
            "term-show": (
                "one term contract with its weekly arithmetic",
                call(tm.term_detail, "code"),
                c.spec("=code"),
            ),
            "term-status": (
                "move a resident in or out, complete or terminate",
                call(tm.set_term_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "claim-add": (
                "report damage or loss against one booking or term",
                call(
                    cl.add_claim,
                    "code",
                    "unit",
                    "description",
                    "unit_charge",
                    actor=True,
                    money=("unit_charge",),
                    kw={
                        "quantity": "quantity",
                        "booking_code": "booking",
                        "term_contract_code": "term_contract",
                        "item_code": "item",
                    },
                ),
                c.spec(
                    "code! unit! description! unit-charge! quantity:int=1",
                    "booking:default= term-contract:default= item:default=",
                ),
            ),
            "claim-list": (
                "damage claims by status and unit",
                call(cl.list_claims, "status", "unit", "limit"),
                c.spec("status unit @limit"),
            ),
            "claim-move": (
                "approve, reject, waive or settle a claim (second person)",
                call(cl.move_claim, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on!"),
            ),
            "charge-run-build": (
                "build a period charge run, shared pool apportioned exactly",
                call(
                    cr.build_charge_run,
                    "code",
                    "property",
                    "period_start",
                    "period_end",
                    actor=True,
                    money_kw={"shared_pool_cents": ("shared_pool", "shared pool")},
                ),
                c.spec("code! property! @period shared-pool:default=0"),
            ),
            "charge-run-list": (
                "charge runs by property and status",
                call(cr.list_charge_runs, "property", "status", "limit"),
                c.spec("property status @limit"),
            ),
            "charge-run-show": (
                "one charge run with lines and source subtotals",
                call(cr.charge_run_detail, "code"),
                c.spec("=code"),
            ),
            "charge-run-move": (
                "post a charge run (second person) or void it with a reason",
                call(
                    cr.move_charge_run,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on", "reason": "reason"},
                ),
                c.spec("=code status! on:default= reason:default="),
            ),
            "peak-add": (
                "draft a peak plan: expected occupancy and sets buffer",
                call(
                    pp.add_peak_plan,
                    "code",
                    "property",
                    "name",
                    "starts",
                    "ends",
                    "occupancy_bps",
                    actor=True,
                    kw={"sets_per_unit": "sets_per_unit", "extra_sets_bps": "extra_bps"},
                ),
                c.spec(
                    "code! property! name! starts! ends! occupancy-bps:int!",
                    "sets-per-unit:int=1 extra-bps:int=0",
                ),
            ),
            "peak-show": (
                "one peak plan with exact required-sets arithmetic",
                call(pp.peak_plan_detail, "code"),
                c.spec("=code"),
            ),
            "peak-status": (
                "approve (second person), activate, complete or cancel a plan",
                call(pp.set_peak_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "occupancy-report": (
                "exact occupancy, guest nights and linen money for a period",
                call(ov.occupancy_report, "property", "period_start", "period_end"),
                c.spec("property! @period"),
            ),
            "overview": (
                "stay readiness digest (exit 1 when not ready)",
                call(ov.stay_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
