"""Textile leaves for lab gates, economics, design and digests.

Split from :mod:`linenloop.cli.textile` at the natural seam: that
module owns specs and programmes, this one owns everything measured
against them. Both register into the single ``textile`` group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import textile_design as design
from linenloop import textile_economics as econ
from linenloop import textile_lab as lab
from linenloop import textile_reports as reports
from linenloop import textile_wear as wear
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, num = c.required, c.integer


def opt(name: str) -> c.ArgSpec:
    """An optional integer flag; absent reads as None, not zero."""
    return (name, {"type": int, "default": None})


def _lab_add(db: Database, a: Args) -> Result:
    row = lab.record_lab_test(
        db,
        c.actor_from(a),
        a.code,
        a.spec,
        a.kind,
        a.tested_on,
        sample_size=a.sample_size,
        batch_code=a.batch,
        shrinkage_warp_bps=a.warp_bps,
        shrinkage_weft_bps=a.weft_bps,
        colourfastness_tenths=a.colourfastness,
        tensile_newtons=a.tensile,
        measured_gsm=a.measured_gsm,
        lab=a.lab or "",
        notes=a.notes or "",
    )
    return row, 0 if row["verdict"] == "pass" else 1


def _batch_gate(db: Database, a: Args) -> Result:
    row = lab.batch_gate(db, a.batch)
    return row, 0 if row["verdict"] == "pass" else 1


def _assess(db: Database, a: Args) -> Result:
    row = econ.assess_repair(
        db,
        c.actor_from(a),
        a.code,
        item_code=a.item,
        repair_cost_cents=parse_cents(a.repair_cost, "repair cost") if a.repair_cost else None,
        age_washes=a.age_washes,
        expected_life_washes=a.expected_life,
        replacement_cents=parse_cents(a.replacement, "replacement") if a.replacement else None,
        piece_tag=a.piece,
        repair_order_code=a.repair_order,
        discount_bps=a.discount_bps,
        washes_per_year=a.washes_per_year,
        on=a.on,
    )
    return row, 1 if row["recommendation"] == "replace" else 0


def _proposal_add(db: Database, a: Args) -> Result:
    return design.add_proposal(
        db,
        c.actor_from(a),
        a.code,
        a.item,
        a.title,
        a.failure_mode,
        a.baseline_bps,
        a.target_bps,
        spec_code=a.spec,
        owner=a.owner or "",
        notes=a.notes or "",
    ), 0


def _proposal_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        row = design.set_proposal_status(
            db,
            c.actor_from(a),
            a.code,
            status,
            on=a.on,
            measured_rate_bps=getattr(a, "measured_bps", None),
        )
        return row, 0

    return handle


def _evidence(db: Database, a: Args) -> Result:
    return design.add_evidence(
        db,
        c.actor_from(a),
        a.code,
        a.source_kind,
        a.source_code,
        quantity=a.quantity,
        observed_on=a.on,
    ), 0


_LAB_ARGS = (
    req("--code"),
    req("--spec"),
    req("--kind"),
    req("--tested-on"),
    num("--sample-size", 1),
    "--batch",
    opt("--warp-bps"),
    opt("--weft-bps"),
    opt("--colourfastness"),
    opt("--tensile"),
    opt("--measured-gsm"),
    "--lab",
    "--notes",
)


def register_leaves(g: SubParsers) -> None:
    c.register_table(
        g,
        {
            "lab-add": (
                "record a lab test gated against its spec (exit 1 on fail)",
                _lab_add,
                _LAB_ARGS,
            ),
            "lab-show": (
                "show one lab test",
                lambda db, a: (lab.get_lab_test(db, a.code), 0),
                ("code",),
            ),
            "lab-list": (
                "list lab tests",
                lambda db, a: (lab.list_lab_tests(db, a.spec, a.kind, a.verdict, a.limit), 0),
                ("--spec", "--kind", "--verdict", c.LIMIT_ARG),
            ),
            "lab-trend": (
                "trend for one spec and test kind",
                lambda db, a: (lab.lab_trend(db, a.spec, a.kind), 0),
                (req("--spec"), req("--kind")),
            ),
            "lab-summary": (
                "lab pass rates per spec and kind",
                lambda db, a: (lab.lab_summary(db, a.item), 0),
                ("--item",),
            ),
            "batch-gate": (
                "lab release gate for a batch (exit 1 unless pass)",
                _batch_gate,
                (req("--batch"),),
            ),
            "assess": (
                "record a repair-vs-replace assessment (exit 1 on replace)",
                _assess,
                (
                    req("--code"),
                    "--item",
                    "--repair-cost",
                    opt("--age-washes"),
                    opt("--expected-life"),
                    "--replacement",
                    "--piece",
                    "--repair-order",
                    num("--discount-bps", 800),
                    num("--washes-per-year", 52),
                    "--on",
                ),
            ),
            "assessment-show": (
                "show one assessment",
                lambda db, a: (econ.get_assessment(db, a.code), 0),
                ("code",),
            ),
            "assessment-list": (
                "list assessments",
                lambda db, a: (econ.list_assessments(db, a.item, a.recommendation, a.limit), 0),
                ("--item", "--recommendation", c.LIMIT_ARG),
            ),
            "break-even": (
                "most a repair may cost before replacement wins",
                lambda db, a: (
                    econ.break_even_repair_cents(
                        parse_cents(a.replacement, "replacement"),
                        a.age_washes,
                        a.expected_life,
                        a.discount_bps,
                        a.washes_per_year,
                    ),
                    0,
                ),
                (
                    req("--replacement"),
                    num("--age-washes"),
                    num("--expected-life"),
                    num("--discount-bps", 800),
                    num("--washes-per-year", 52),
                ),
            ),
            "fleet-economics": (
                "piece ages and repair history for an item",
                lambda db, a: (econ.fleet_economics(db, a.item, a.as_of), 0),
                (req("--item"), "--as-of"),
            ),
            "failures": (
                "field failure-mode Pareto",
                lambda db, a: (design.failure_modes(db, a.item, a.period_start, a.period_end), 0),
                ("--item", "--period-start", "--period-end"),
            ),
            "field-signals": (
                "bench and lab signals for an item",
                lambda db, a: (design.field_signals(db, a.item), 0),
                (req("--item"),),
            ),
            "proposal-add": (
                "propose a design change with baseline and target",
                _proposal_add,
                (
                    req("--code"),
                    req("--item"),
                    req("--title"),
                    req("--failure-mode"),
                    num("--baseline-bps"),
                    num("--target-bps"),
                    "--spec",
                    "--owner",
                    "--notes",
                ),
            ),
            "proposal-show": (
                "show one design proposal",
                lambda db, a: (design.get_proposal(db, a.code), 0),
                ("code",),
            ),
            "proposal-list": (
                "list design proposals",
                lambda db, a: (design.list_proposals(db, a.item, a.status, a.limit), 0),
                ("--item", "--status", c.LIMIT_ARG),
            ),
            "proposal-evidence": (
                "attach inspection/repair/lab evidence to a proposal",
                _evidence,
                ("code", req("--source-kind"), req("--source-code"), num("--quantity", 1), "--on"),
            ),
            "digest": (
                "headline textile state",
                lambda db, a: (reports.textile_digest(db, a.as_of), 0),
                ("--as-of",),
            ),
            "item-card": (
                "one item's whole textile story",
                lambda db, a: (reports.item_textile_card(db, a.item, a.as_of), 0),
                (req("--item"), "--as-of"),
            ),
            "stale-specs": (
                "approved specs older than the horizon (exit 1 when any)",
                lambda db, a: c.negative(reports.stale_specs(db, a.as_of, a.older_than_days)),
                ("--as-of", num("--older-than-days", 365)),
            ),
            "design-outcomes": (
                "measured proposals, promised vs delivered",
                lambda db, a: (reports.design_outcomes(db), 0),
                (),
            ),
            "lab-alerts": (
                "failing or worsening lab trends (exit 1 when any)",
                lambda db, a: c.negative(lab.lab_alerts(db)),
                (),
            ),
            "retest-due": (
                "approved specs missing recent lab evidence (exit 1 when any)",
                lambda db, a: c.negative(lab.retest_due(db, a.as_of, a.within_days)),
                ("--as-of", num("--within-days", 90)),
            ),
            "sensitivity": (
                "recommendation across discount rates",
                lambda db, a: (
                    econ.sensitivity(
                        parse_cents(a.repair_cost, "repair cost"),
                        parse_cents(a.replacement, "replacement"),
                        a.age_washes,
                        a.expected_life,
                    ),
                    0,
                ),
                (
                    req("--repair-cost"),
                    req("--replacement"),
                    num("--age-washes"),
                    num("--expected-life"),
                ),
            ),
            "assessment-summary": (
                "assessment counts and identified saving",
                lambda db, a: (econ.assessment_summary(db), 0),
                (),
            ),
            "pipeline": (
                "open proposals by stage and age",
                lambda db, a: (design.proposal_pipeline(db, a.as_of), 0),
                ("--as-of",),
            ),
            "top-failures": (
                "dominant failure mode per item",
                lambda db, a: (design.top_failure_by_item(db), 0),
                (),
            ),
            "review": (
                "one period's textile activity",
                lambda db, a: (reports.monthly_review(db, a.period_start, a.period_end), 0),
                c.PERIOD_ARGS,
            ),
            "risk-register": (
                "open textile risks, severity first (exit 1 when any)",
                lambda db, a: c.negative(reports.risk_register(db, a.as_of)),
                ("--as-of",),
            ),
            "wear": (
                "wear, projected life and cost per wash for a pairing",
                lambda db, a: (wear.programme_economics(db, a.spec, a.programme), 0),
                (req("--spec"), req("--programme")),
            ),
            "compare-programmes": (
                "programmes for a spec, compatible then cheapest",
                lambda db, a: (wear.compare_programmes(db, a.spec), 0),
                (req("--spec"),),
            ),
            "care-label": (
                "care guidance derived from a spec",
                lambda db, a: (wear.care_label(db, a.spec), 0),
                (req("--spec"),),
            ),
            "headroom": (
                "lab headroom distribution for a test kind",
                lambda db, a: (lab.headroom_distribution(db, a.kind), 0),
                (req("--kind"),),
            ),
            "lab-failures": (
                "failing lab tests per spec in a period (exit 1 when any)",
                lambda db, a: c.negative(
                    lab.lab_failures_by_spec(db, a.period_start, a.period_end)
                ),
                c.PERIOD_ARGS,
            ),
            "replacement-wave": (
                "pieces bucketed by life used for an item",
                lambda db, a: (econ.replacement_wave(db, a.item, a.as_of), 0),
                (req("--item"), "--as-of"),
            ),
            "repair-history": (
                "repair outcomes per month for an item",
                lambda db, a: (econ.repair_history_by_month(db, a.item), 0),
                (req("--item"),),
            ),
            "proposal-impact": (
                "defects avoided per year by a proposal",
                lambda db, a: (design.proposal_impact(db, a.code, a.annual_sampled), 0),
                ("code", num("--annual-sampled", 10000)),
            ),
            "evidence-summary": (
                "evidence records per proposal and source",
                lambda db, a: (design.evidence_summary(db), 0),
                (),
            ),
            "temperature-sweep": (
                "projected life across wash temperatures",
                lambda db, a: (wear.temperature_sweep(db, a.spec, a.programme), 0),
                (req("--spec"), req("--programme")),
            ),
            "contract-exposure": (
                "contracts promising uncovered items (exit 1 when any)",
                lambda db, a: c.negative(reports.contract_exposure(db, a.as_of)),
                ("--as-of",),
            ),
        },
    )
    for verb, status in (
        ("proposal-review", "under_review"),
        ("proposal-approve", "approved"),
        ("proposal-reject", "rejected"),
        ("proposal-implement", "implemented"),
        ("proposal-withdraw", "withdrawn"),
    ):
        c.leaf(g, verb, f"mark a proposal {status}", _proposal_status(status), "code", "--on")
    c.leaf(
        g,
        "proposal-measure",
        "measure an implemented proposal",
        _proposal_status("measured"),
        "code",
        "--on",
        opt("--measured-bps"),
    )
