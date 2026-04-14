"""Textile design-proposal and digest leaves.

Split from :mod:`linenloop.cli.textile_ops` at the design seam:
that module owns lab gates and economics, this one owns design
proposals, evidence and the reporting digests measured against
specs and programmes. Both register into the single ``textile``
group; this table registers after the lab/economics table and
before the proposal verb leaves, exactly as before the split.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import textile_design as design
from linenloop import textile_design_reports as design_reports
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


def _opt(name: str) -> c.ArgSpec:
    """An optional integer flag; absent reads as None, not zero."""
    return (name, {"type": int, "default": None})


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


_evidence = c.call_handler(
    design.add_evidence,
    "code",
    "source_kind",
    "source_code",
    actor=True,
    kw={"quantity": "quantity", "observed_on": "on"},
)


def register_design_leaves(g: SubParsers) -> None:
    c.register_table(
        g,
        {
            "proposal-add": (
                "propose a design change with baseline and target",
                _proposal_add,
                c.spec(
                    "code! item! title! failure-mode! baseline-bps:int!",
                    "target-bps:int! spec owner notes",
                ),
            ),
            "proposal-show": (
                "show one design proposal",
                lambda db, a: (design.get_proposal(db, a.code), 0),
                c.spec("=code"),
            ),
            "proposal-list": (
                "list design proposals",
                lambda db, a: (design.list_proposals(db, a.item, a.status, a.limit), 0),
                c.spec("item status @limit"),
            ),
            "proposal-evidence": (
                "attach inspection/repair/lab evidence to a proposal",
                _evidence,
                c.spec("=code source-kind! source-code! quantity:int=1 on"),
            ),
            "digest": (
                "headline textile state",
                lambda db, a: (reports.textile_digest(db, a.as_of), 0),
                c.spec("as-of"),
            ),
            "item-card": (
                "one item's whole textile story",
                lambda db, a: (reports.item_textile_card(db, a.item, a.as_of), 0),
                c.spec("item! as-of"),
            ),
            "stale-specs": (
                "approved specs older than the horizon (exit 1 when any)",
                lambda db, a: c.negative(reports.stale_specs(db, a.as_of, a.older_than_days)),
                c.spec("as-of older-than-days:int=365"),
            ),
            "design-outcomes": (
                "measured proposals, promised vs delivered",
                lambda db, a: (reports.design_outcomes(db), 0),
                c.spec(),
            ),
            "lab-alerts": (
                "failing or worsening lab trends (exit 1 when any)",
                lambda db, a: c.negative(lab.lab_alerts(db)),
                c.spec(),
            ),
            "retest-due": (
                "approved specs missing recent lab evidence (exit 1 when any)",
                lambda db, a: c.negative(lab.retest_due(db, a.as_of, a.within_days)),
                c.spec("as-of within-days:int=90"),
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
                c.spec("repair-cost! replacement! age-washes:int! expected-life:int!"),
            ),
            "assessment-summary": (
                "assessment counts and identified saving",
                lambda db, a: (econ.assessment_summary(db), 0),
                c.spec(),
            ),
            "pipeline": (
                "open proposals by stage and age",
                lambda db, a: (design_reports.proposal_pipeline(db, a.as_of), 0),
                c.spec("as-of"),
            ),
            "top-failures": (
                "dominant failure mode per item",
                lambda db, a: (design_reports.top_failure_by_item(db), 0),
                c.spec(),
            ),
            "review": (
                "one period's textile activity",
                lambda db, a: (reports.monthly_review(db, a.period_start, a.period_end), 0),
                c.PERIOD_ARGS,
            ),
            "risk-register": (
                "open textile risks, severity first (exit 1 when any)",
                lambda db, a: c.negative(reports.risk_register(db, a.as_of)),
                c.spec("as-of"),
            ),
            "wear": (
                "wear, projected life and cost per wash for a pairing",
                lambda db, a: (wear.programme_economics(db, a.spec, a.programme), 0),
                c.spec("spec! programme!"),
            ),
            "compare-programmes": (
                "programmes for a spec, compatible then cheapest",
                lambda db, a: (wear.compare_programmes(db, a.spec), 0),
                c.spec("spec!"),
            ),
            "care-label": (
                "care guidance derived from a spec",
                lambda db, a: (wear.care_label(db, a.spec), 0),
                c.spec("spec!"),
            ),
            "headroom": (
                "lab headroom distribution for a test kind",
                lambda db, a: (lab.headroom_distribution(db, a.kind), 0),
                c.spec("kind!"),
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
                c.spec("item! as-of"),
            ),
            "repair-history": (
                "repair outcomes per month for an item",
                lambda db, a: (econ.repair_history_by_month(db, a.item), 0),
                c.spec("item!"),
            ),
            "proposal-impact": (
                "defects avoided per year by a proposal",
                lambda db, a: (design_reports.proposal_impact(db, a.code, a.annual_sampled), 0),
                c.spec("=code annual-sampled:int=10000"),
            ),
            "evidence-summary": (
                "evidence records per proposal and source",
                lambda db, a: (design_reports.evidence_summary(db), 0),
                c.spec(),
            ),
            "temperature-sweep": (
                "projected life across wash temperatures",
                lambda db, a: (wear.temperature_sweep(db, a.spec, a.programme), 0),
                c.spec("spec! programme!"),
            ),
            "contract-exposure": (
                "contracts promising uncovered items (exit 1 when any)",
                lambda db, a: c.negative(reports.contract_exposure(db, a.as_of)),
                c.spec("as-of"),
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
        _opt("--measured-bps"),
    )
