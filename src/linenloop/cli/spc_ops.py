"""SPC operations leaves: bias, supplier quality, NCRs, overview.

Shares the ``spc`` group registered in :mod:`linenloop.cli.spc`.
Exit 1 is the negative answer: a bias study that is not
acceptable, a scorecard grading D, an overview that is not
ready. Money flags are integer cents; measurements milli-units.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import spc_audits, spc_bias, spc_ncr, spc_overview, spc_scorecards
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
bi, au, sc, nc, ov = spc_bias, spc_audits, spc_scorecards, spc_ncr, spc_overview


def _bias_reading(db: Database, a: Args) -> Result:
    result = bi.add_bias_readings(
        db, c.actor_from(a), a.study, [(a.reference_milli, a.trial, a.value_milli)]
    )
    return result, 0


def _bias_analyse(db: Database, a: Args) -> Result:
    result = bi.analyse_bias(db, c.actor_from(a), a.code, a.on)
    return result, 0 if result["verdict"] in ("acceptable", "unrated") else 1


def _scorecard_add(db: Database, a: Args) -> Result:
    result = sc.add_scorecard(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        a.period_start,
        a.period_end,
        a.lots_received,
        a.lots_rejected,
        a.units_received,
        a.defects,
        a.deliveries,
        a.deliveries_on_time,
        audit_code=a.audit or "",
        cost_cents=a.cost_cents,
    )
    return result, 1 if result["grade"] == "D" else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "bias-add": (
                "open a bias and linearity study against a gauge",
                call(
                    bi.add_bias_study,
                    "code",
                    "name",
                    "gauge",
                    "characteristic",
                    "studied_on",
                    actor=True,
                    kw={"tolerance_milli": "tolerance_milli"},
                ),
                c.spec(
                    "code! name! gauge! characteristic! studied-on!",
                    "tolerance-milli:int=0",
                ),
            ),
            "bias-reading-add": (
                "add one reference-standard reading to a bias study",
                _bias_reading,
                c.spec("study! reference-milli:int! trial:int! value-milli:int!"),
            ),
            "bias-analyse": (
                "analyse a bias study (exit 1 when not acceptable)",
                _bias_analyse,
                c.spec("=code on!"),
            ),
            "audit-add": (
                "plan a supplier quality audit",
                call(
                    au.add_audit,
                    "code",
                    "supplier",
                    "kind",
                    "auditor",
                    "audited_on",
                    actor=True,
                ),
                c.spec("code! supplier! kind! auditor! audited-on!"),
            ),
            "audit-section-add": (
                "score one section of a supplier audit",
                call(
                    au.add_audit_section,
                    "code",
                    "section",
                    "earned",
                    "possible",
                    actor=True,
                ),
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
                "supplier audits by supplier and status",
                call(au.list_audits, "supplier", "status", "limit"),
                c.spec("supplier status @limit"),
            ),
            "scorecard-add": (
                "draft a supplier scorecard for a period (exit 1 on grade D)",
                _scorecard_add,
                c.spec(
                    "code! supplier! @period lots-received:int! lots-rejected:int!",
                    "units-received:int! defects:int! deliveries:int!",
                    "deliveries-on-time:int! audit cost-cents:int=0",
                ),
            ),
            "scorecard-finalise": (
                "finalise a scorecard (second person)",
                call(sc.finalise_scorecard, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "scorecard-list": (
                "supplier scorecards by supplier and status",
                call(sc.list_scorecards, "supplier", "status", "limit"),
                c.spec("supplier status @limit"),
            ),
            "ncr-add": (
                "raise a nonconformance record",
                call(
                    nc.add_ncr,
                    "code",
                    "source",
                    "category",
                    "opened_on",
                    "owner",
                    actor=True,
                    kw={
                        "supplier": "supplier",
                        "process": "process",
                        "severity": "severity",
                        "qty_affected": "qty",
                        "cost_cents": "cost_cents",
                        "due_on": "due_on",
                    },
                ),
                c.spec(
                    "code! source! category! opened-on! owner!",
                    "supplier:default= process:default= severity:default=major",
                    "qty:int=1 cost-cents:int=0 due-on:default=",
                ),
            ),
            "ncr-move": (
                "move an NCR; closing needs root cause and a second person",
                call(
                    nc.move_ncr,
                    "code",
                    "status",
                    "on",
                    actor=True,
                    kw={"root_cause": "root_cause"},
                ),
                c.spec("=code status! on! root-cause:default="),
            ),
            "ncr-list": (
                "nonconformances by status, supplier and category",
                call(nc.list_ncrs, "status", "supplier", "category", "limit"),
                c.spec("status supplier category @limit"),
            ),
            "ncr-pareto": (
                "defect categories ranked, shares summing to 10000 bps",
                call(nc.ncr_pareto, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "ncr-trend": (
                "monthly NCR trend with recurring category/supplier pairs",
                call(nc.ncr_trend, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "overview": (
                "SPC readiness digest (exit 1 when not ready)",
                call(ov.spc_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
