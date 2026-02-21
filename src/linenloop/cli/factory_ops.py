"""Factory operations leaves: issues, paint, ESD, charges, audits.

Shares the ``factory`` group registered in
:mod:`linenloop.cli.factory`. Exit 1 is the negative answer: an
overdue-issue or ESD-due report with rows, a paint batch or ESD
test that fails, a compliance report that is not compliant, an
overview that is not ready. Money flags are integer cents,
particle counts and ohms exact integers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    factory_audits,
    factory_charges,
    factory_esd,
    factory_issues,
    factory_overview,
    factory_paint,
    factory_repairs,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.factory_common import parse_particles

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
is_, pa, es, re_, ch, au, ov = (
    factory_issues,
    factory_paint,
    factory_esd,
    factory_repairs,
    factory_charges,
    factory_audits,
    factory_overview,
)


def _paint_add(db: Database, a: Args) -> Result:
    result = pa.add_paint_batch(
        db,
        c.actor_from(a),
        a.code,
        a.plant,
        a.line,
        a.garments,
        parse_particles(a.particles),
        a.washed_on,
        wash_temp_c=a.wash_temp_c,
    )
    return result, 0 if result["verdict"] == "pass" else 1


def _esd_test_add(db: Database, a: Args) -> Result:
    result = es.add_esd_test(
        db,
        c.actor_from(a),
        a.code,
        a.garment,
        a.tested_on,
        a.resistance_ohms,
        tester=a.tester or "",
    )
    return result, 0 if result["verdict"] == "pass" else 1


def _esd_due(db: Database, a: Args) -> Result:
    rows = es.esd_due(db, a.as_of, within_days=a.within_days, plant_code=a.plant)
    return rows, 1 if any(row["overdue"] for row in rows) else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "issue-add": (
                "issue a garment to a coded worker",
                call(
                    is_.add_issue,
                    "code",
                    "worker",
                    "garment",
                    "issued_on",
                    "due_back_on",
                    actor=True,
                    kw={"condition_out": "condition_out"},
                ),
                c.spec(
                    "code! worker! garment! issued-on! due-back-on!",
                    "condition-out:default=good",
                ),
            ),
            "issue-return": (
                "return a garment (damaged to repair, else laundry)",
                call(
                    is_.return_issue,
                    "code",
                    "on",
                    actor=True,
                    kw={"condition_in": "condition_in"},
                ),
                c.spec("=code on! condition-in:default=soiled"),
            ),
            "issue-lost": (
                "close an issue as lost at replacement cost",
                call(is_.lose_issue, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "issue-overdue": (
                "open issues past due-back (exit 1 when any)",
                call(is_.overdue_issues, "as_of", kw={"plant_code": "plant"}, negative_rows=True),
                c.spec("as-of! plant"),
            ),
            "paint-add": (
                "record a paint-shop wash batch (exit 1 when it fails)",
                _paint_add,
                c.spec(
                    "code! plant! line! garments:int! particles! washed-on!",
                    "wash-temp-c:int=60",
                ),
            ),
            "paint-validate": (
                "validate a paint batch (second person)",
                call(pa.validate_paint_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "paint-list": (
                "paint batches by plant and status",
                call(pa.list_paint_batches, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "esd-test-add": (
                "record an ESD resistance test in ohms (exit 1 on fail)",
                _esd_test_add,
                c.spec("code! garment! tested-on! resistance-ohms:int! tester"),
            ),
            "esd-due": (
                "ESD garments overdue or due retest (exit 1 when overdue)",
                _esd_due,
                c.spec("as-of! within-days:int=30 plant"),
            ),
            "esd-list": (
                "ESD tests by garment and status",
                call(es.list_esd_tests, "garment", "status", "limit"),
                c.spec("garment status @limit"),
            ),
            "repair-add": (
                "open a repair; decision follows the threshold rule",
                call(
                    re_.add_repair,
                    "code",
                    "garment",
                    "fault",
                    "opened_on",
                    "repair_cents",
                    actor=True,
                    kw={"threshold_bps": "threshold_bps"},
                ),
                c.spec(
                    "code! garment! fault! opened-on! repair-cents:int!",
                    "threshold-bps:int=6000",
                ),
            ),
            "repair-approve": (
                "approve a repair decision (second person)",
                call(re_.approve_repair, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "repair-complete": (
                "complete an approved repair or replacement",
                call(re_.complete_repair, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "charge-add": (
                "draft a charge run apportioned by line and shift",
                call(
                    ch.add_charge_run,
                    "code",
                    "plant",
                    "period_start",
                    "period_end",
                    actor=True,
                    kw={"pool_cents": "pool_cents"},
                ),
                c.spec("code! plant! @period pool-cents:int=0"),
            ),
            "charge-finalise": (
                "finalise a charge run (second person)",
                call(ch.finalise_charge_run, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "charge-show": (
                "one charge run with its apportioned lines",
                call(ch.charge_detail, "code"),
                c.spec("=code"),
            ),
            "audit-add": (
                "plan a compliance audit for one regime",
                call(
                    au.add_audit,
                    "code",
                    "plant",
                    "kind",
                    "auditor",
                    "audited_on",
                    actor=True,
                ),
                c.spec("code! plant! kind! auditor! audited-on!"),
            ),
            "audit-section-add": (
                "score one section of a compliance audit",
                call(au.add_audit_section, "code", "section", "earned", "possible", actor=True),
                c.spec("code! section! earned:int! possible:int!"),
            ),
            "audit-close": (
                "close an audit with findings (second person)",
                call(
                    au.close_audit,
                    "code",
                    "on",
                    actor=True,
                    kw={
                        "critical_count": "critical",
                        "major_count": "major",
                        "minor_count": "minor",
                        "corrective_action": "corrective_action",
                    },
                ),
                c.spec(
                    "=code on! critical:int=0 major:int=0 minor:int=0",
                    "corrective-action:default=",
                ),
            ),
            "audit-list": (
                "compliance audits by plant and status",
                call(au.list_audits, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "compliance": (
                "plant compliance report (exit 1 when not compliant)",
                call(au.compliance_report, "plant", "as_of", negative_unless_key="compliant"),
                c.spec("plant! as-of!"),
            ),
            "overview": (
                "factory readiness digest (exit 1 when not ready)",
                call(ov.factory_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
