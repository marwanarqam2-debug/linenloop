"""Pharma command group: grades, programmes, gowning, batch planning.

Limits and doses are integers named so (``--particle-05-limit``,
``--min-dose-deci-kgy`` is 25.0 kGy at 250), money is integer cents
(``--price-per-set-cents``), so every record is reproducible from the
command line. Exit 1 is the negative answer: an operator who may not
gown for a programme. Dates decisions depend on are explicit flags;
nothing reads the clock. Batch decisions, tests, validation and
quality records live in :mod:`linenloop.cli.pharma_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import pharma_batches, pharma_gowning, pharma_grades, pharma_programmes
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.pharma_ops import register_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
gr, pr, gw, ba = pharma_grades, pharma_programmes, pharma_gowning, pharma_batches


def _programme_add(db: Database, a: Args) -> Result:
    result = pr.add_programme(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.customer,
        a.plant,
        a.grade,
        a.change_frequency,
        a.max_wear_minutes,
        a.changes_per_shift,
        a.price_per_set_cents,
        a.effective_from,
        sterile_required=a.sterile_required,
        effective_to=a.effective_to or "",
    )
    return result, 0


def _batch_plan(db: Database, a: Args) -> Result:
    result = ba.plan_batch(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.method,
        a.quantity_sets,
        a.min_dose_deci_kgy,
        a.max_dose_deci_kgy,
        a.planned_on,
        plant_code=a.plant or "",
        required_dosimeters=a.required_dosimeters,
        shelf_life_days=a.shelf_life_days,
    )
    return result, 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "pharma",
        "pharma and cleanroom garments: grades, programmes, gowning, sterilisation",
    )
    c.register_table(
        group,
        {
            "grade-add": (
                "draft a cleanroom grade with integer particle limits",
                call(
                    gr.add_grade,
                    "code",
                    "name",
                    "system",
                    "class_label",
                    "particle_05_limit",
                    "particle_5_limit",
                    "microbial_limit_cfu",
                    actor=True,
                    kw={"air_changes_per_hour": "air_changes_per_hour"},
                ),
                c.spec(
                    "code! name! system! class-label! particle-05-limit:int!",
                    "particle-5-limit:int! microbial-limit-cfu:int!",
                    "air-changes-per-hour:int=0",
                ),
            ),
            "grade-list": (
                "cleanroom grades",
                call(gr.list_grades, "status", "system", "limit"),
                c.spec("status system @limit"),
            ),
            "grade-show": (
                "one cleanroom grade",
                call(gr.get_grade, "code"),
                c.spec("=code"),
            ),
            "grade-status": (
                "activate or retire a cleanroom grade",
                call(gr.set_grade_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "programme-add": (
                "draft a GMP garment programme for a grade",
                _programme_add,
                c.spec(
                    "code! name! customer! plant! grade! change-frequency!",
                    "max-wear-minutes:int! changes-per-shift:int!",
                    "price-per-set-cents:int! effective-from! effective-to",
                    "sterile-required:flag",
                ),
            ),
            "programme-list": (
                "garment programmes",
                call(pr.list_programmes, "status", "customer", "grade", "limit"),
                c.spec("status customer grade @limit"),
            ),
            "programme-show": (
                "one programme with its garment set",
                call(pr.get_programme, "code"),
                c.spec("=code"),
            ),
            "garment-add": (
                "add one garment line to a programme set",
                call(
                    pr.add_garment,
                    "programme",
                    "item",
                    "role",
                    "quantity_per_set",
                    actor=True,
                ),
                c.spec("programme! item! role! quantity-per-set:int!"),
            ),
            "programme-status": (
                "activate, suspend or retire a programme",
                call(pr.set_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "gowning-add": (
                "open a gowning qualification for an operator code",
                call(
                    gw.add_qualification,
                    "code",
                    "operator",
                    "programme",
                    actor=True,
                    kw={"required_passes": "required_passes"},
                ),
                c.spec("code! operator! programme! required-passes:int=3"),
            ),
            "gowning-attempt": (
                "record one assessed gowning attempt",
                call(
                    gw.record_attempt,
                    "code",
                    "on",
                    "result",
                    "assessor",
                    actor=True,
                    kw={"particle_count": "particle_count", "validity_days": "validity_days"},
                ),
                c.spec(
                    "=code on! result! assessor! particle-count:int=0",
                    "validity-days:int=365",
                ),
            ),
            "gowning-check": (
                "may an operator gown for a programme (exit 1 if not)",
                call(
                    gw.operator_qualified,
                    "operator",
                    "programme",
                    "on",
                    negative_unless_key="qualified",
                ),
                c.spec("operator! programme! on!"),
            ),
            "gowning-status": (
                "expire or revoke a gowning qualification",
                call(gw.set_qualification_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "batch-plan": (
                "plan a sterilisation batch from an active programme",
                _batch_plan,
                c.spec(
                    "code! programme! method! quantity-sets:int!",
                    "min-dose-deci-kgy:int! max-dose-deci-kgy:int! planned-on!",
                    "plant required-dosimeters:int=3 shelf-life-days:int=180",
                ),
            ),
            "batch-list": (
                "sterilisation batches",
                call(ba.list_batches, "status", "programme", "limit"),
                c.spec("status programme @limit"),
            ),
            "batch-show": (
                "one batch with its dose evidence",
                call(ba.get_batch, "code"),
                c.spec("=code"),
            ),
        },
    )
    register_ops(group)
