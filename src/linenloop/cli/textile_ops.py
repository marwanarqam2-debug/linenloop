"""Textile leaves for lab gates and economics.

Design-proposal and digest leaves live in
:mod:`linenloop.cli.textile_design_ops`, registered after these
so leaf order is unchanged.

Split from :mod:`linenloop.cli.textile` at the natural seam: that
module owns specs and programmes, this one owns everything measured
against them. Both register into the single ``textile`` group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import textile_design as design
from linenloop import textile_economics as econ
from linenloop import textile_lab as lab
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.textile_design_ops import register_design_leaves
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
                c.spec("=code"),
            ),
            "lab-list": (
                "list lab tests",
                lambda db, a: (lab.list_lab_tests(db, a.spec, a.kind, a.verdict, a.limit), 0),
                c.spec("spec kind verdict @limit"),
            ),
            "lab-trend": (
                "trend for one spec and test kind",
                lambda db, a: (lab.lab_trend(db, a.spec, a.kind), 0),
                c.spec("spec! kind!"),
            ),
            "lab-summary": (
                "lab pass rates per spec and kind",
                lambda db, a: (lab.lab_summary(db, a.item), 0),
                c.spec("item"),
            ),
            "batch-gate": (
                "lab release gate for a batch (exit 1 unless pass)",
                _batch_gate,
                c.spec("batch!"),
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
                c.spec("=code"),
            ),
            "assessment-list": (
                "list assessments",
                lambda db, a: (econ.list_assessments(db, a.item, a.recommendation, a.limit), 0),
                c.spec("item recommendation @limit"),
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
                c.spec(
                    "replacement! age-washes:int! expected-life:int!",
                    "discount-bps:int=800 washes-per-year:int=52",
                ),
            ),
            "fleet-economics": (
                "piece ages and repair history for an item",
                lambda db, a: (econ.fleet_economics(db, a.item, a.as_of), 0),
                c.spec("item! as-of"),
            ),
            "failures": (
                "field failure-mode Pareto",
                lambda db, a: (design.failure_modes(db, a.item, a.period_start, a.period_end), 0),
                c.spec("item period-start period-end"),
            ),
            "field-signals": (
                "bench and lab signals for an item",
                lambda db, a: (design.field_signals(db, a.item), 0),
                c.spec("item!"),
            ),
        },
    )
    register_design_leaves(g)
