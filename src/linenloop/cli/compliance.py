"""Compliance command groups: quality inspection and safety."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from linenloop import defects, inspections, quality_reports, sampling
from linenloop.cli import common as c
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _plan(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
    plan = sampling.plan_for_lot(a.lot_size, a.aql_bps)
    result = asdict(plan)
    result["producer_risk"] = round(sampling.producer_risk(plan), 4)
    result["oc_curve"] = sampling.oc_curve(plan, (0, plan.aql_basis_points, 1000, 2500))
    return result, 0


def _close(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
    row = inspections.close_inspection(db, c.actor_from(a), a.code, a.disposition)
    # A rejected lot is a negative answer scripts should notice.
    return row, 1 if row["decision"] == "reject" else 0


def register(groups: SubParsers) -> None:
    defect = c.add_group(groups, "defect", "quality defect codes")
    c.leaf(
        defect,
        "add",
        "add a defect code",
        lambda db, a: (
            defects.add_defect_code(db, c.actor_from(a), a.code, a.name, a.category, a.severity),
            0,
        ),
        c.required("--code"),
        c.required("--name"),
        c.required("--category"),
        c.defaulted("--severity", "major"),
    )
    c.leaf(
        defect,
        "list",
        "list defect codes with recorded quantities",
        lambda db, a: (defects.list_defect_codes(db, a.category, a.status), 0),
        "--category",
        "--status",
    )
    c.leaf(
        defect,
        "retire",
        "retire a defect code",
        lambda db, a: (defects.retire_defect_code(db, c.actor_from(a), a.code), 0),
        "code",
    )

    quality = c.add_group(groups, "inspection", "lot quality inspections")
    c.leaf(
        quality,
        "plan",
        "preview the sampling plan for a lot size and AQL",
        _plan,
        c.integer("--lot-size"),
        c.integer("--aql-bps", 250),
    )
    c.leaf(
        quality,
        "open",
        "open an inspection with its plan fixed",
        lambda db, a: (
            inspections.open_inspection(
                db,
                c.actor_from(a),
                a.code,
                a.lot_size,
                a.aql_bps,
                plant_code=a.plant,
                item_code=a.item,
                batch_code=a.batch,
                inspector=a.inspector,
                inspected_on=a.on,
            ),
            0,
        ),
        c.required("--code"),
        c.integer("--lot-size"),
        c.integer("--aql-bps", 250),
        "--plant",
        "--item",
        "--batch",
        c.defaulted("--inspector", ""),
        "--on",
    )
    c.leaf(
        quality,
        "record",
        "record defects found in the sample",
        lambda db, a: (
            inspections.record_defects(
                db, c.actor_from(a), a.code, c.parse_quantities(a.defects, "defects")
            ),
            0,
        ),
        "code",
        c.required("--defects"),
    )
    c.leaf(
        quality,
        "list",
        "list inspections",
        lambda db, a: (inspections.list_inspections(db, a.status, a.plant, a.limit), 0),
        "--status",
        "--plant",
        c.integer("--limit", 500),
    )
    c.leaf(
        quality,
        "show",
        "show one inspection",
        lambda db, a: (inspections.get_inspection(db, a.code), 0),
        "code",
    )
    c.leaf(
        quality,
        "defects",
        "defects recorded on an inspection",
        lambda db, a: (inspections.list_inspection_defects(db, a.code), 0),
        "code",
    )
    c.leaf(
        quality,
        "close",
        "decide the lot (exit 1 when rejected)",
        _close,
        "code",
        "--disposition",
    )
    c.leaf(
        quality,
        "cancel",
        "cancel an open inspection",
        lambda db, a: (inspections.cancel_inspection(db, c.actor_from(a), a.code), 0),
        "code",
    )
    for name, fn, help_text in (
        ("pareto", quality_reports.defect_pareto, "defect Pareto for a period"),
        ("yield", quality_reports.first_pass_yield, "first-pass yield by plant and item"),
        ("defect-rate", quality_reports.defect_rate, "defects per thousand sampled"),
        ("inspectors", quality_reports.inspector_summary, "lots and rejections per inspector"),
    ):
        c.leaf(
            quality,
            name,
            help_text,
            lambda db, a, f=fn: (f(db, a.period_start, a.period_end), 0),
            c.required("--period-start"),
            c.required("--period-end"),
        )
