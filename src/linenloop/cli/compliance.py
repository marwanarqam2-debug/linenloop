"""Compliance command groups: quality inspection and safety."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from linenloop import actions, defects, incidents, inspections, quality_reports, sampling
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
    _register_quality(groups)
    _register_safety(groups)


def _period_report(fn: Any) -> c.Handler:
    def handle(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        return fn(db, a.period_start, a.period_end), 0

    return handle


def _register_quality(groups: SubParsers) -> None:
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
            _period_report(fn),
            c.required("--period-start"),
            c.required("--period-end"),
        )


def _register_safety(groups: SubParsers) -> None:
    incident = c.add_group(groups, "incident", "incidents and near misses")
    c.leaf(
        incident,
        "report",
        "report an incident or near miss",
        lambda db, a: (
            incidents.report_incident(
                db,
                c.actor_from(a),
                a.code,
                a.kind,
                a.severity,
                a.occurred,
                a.description,
                plant_code=a.plant,
                staff_code=a.staff,
                location=a.location,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--kind"),
        c.required("--severity"),
        c.required("--occurred"),
        c.required("--description"),
        "--plant",
        "--staff",
        c.defaulted("--location", ""),
    )
    c.leaf(
        incident,
        "list",
        "list incidents",
        lambda db, a: (incidents.list_incidents(db, a.status, a.severity, a.plant, a.limit), 0),
        "--status",
        "--severity",
        "--plant",
        c.integer("--limit", 500),
    )
    c.leaf(
        incident,
        "show",
        "show one incident",
        lambda db, a: (incidents.get_incident(db, a.code), 0),
        "code",
    )
    c.leaf(
        incident,
        "investigate",
        "record investigation findings and root cause",
        lambda db, a: (
            incidents.investigate_incident(
                db, c.actor_from(a), a.code, a.investigation, a.root_cause
            ),
            0,
        ),
        "code",
        c.required("--investigation"),
        c.defaulted("--root-cause", ""),
    )
    c.leaf(
        incident,
        "close",
        "close an investigated incident with no open actions",
        lambda db, a: (incidents.close_incident(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        incident,
        "rates",
        "incident counts by kind and severity",
        lambda db, a: (incidents.incident_rates(db, a.period_start, a.period_end), 0),
        c.required("--period-start"),
        c.required("--period-end"),
    )
    c.leaf(
        incident,
        "days-since",
        "days since the last incident (near misses excluded)",
        lambda db, a: (incidents.days_since_last_incident(db, a.as_of, a.plant), 0),
        c.required("--as-of"),
        "--plant",
    )

    action = c.add_group(groups, "action", "corrective actions from investigations")
    c.leaf(
        action,
        "add",
        "add a corrective action to an incident",
        lambda db, a: (
            actions.add_action(
                db,
                c.actor_from(a),
                a.code,
                a.incident,
                a.description,
                a.due,
                owner_code=a.owner,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--incident"),
        c.required("--description"),
        c.required("--due"),
        "--owner",
    )
    c.leaf(
        action,
        "list",
        "list corrective actions",
        lambda db, a: (actions.list_actions(db, a.incident, a.status, a.owner, a.limit), 0),
        "--incident",
        "--status",
        "--owner",
        c.integer("--limit", 500),
    )
    c.leaf(
        action, "show", "show one action", lambda db, a: (actions.get_action(db, a.code), 0), "code"
    )
    c.leaf(
        action,
        "start",
        "start work on an action",
        lambda db, a: (actions.start_action(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        action,
        "complete",
        "complete an action with evidence",
        lambda db, a: (actions.complete_action(db, c.actor_from(a), a.code, a.evidence), 0),
        "code",
        c.required("--evidence"),
    )
    c.leaf(
        action,
        "verify",
        "verify a completed action (second person)",
        lambda db, a: (actions.verify_action(db, c.actor_from(a), a.code), 0),
        "code",
    )
    c.leaf(
        action,
        "cancel",
        "cancel an action with a reason",
        lambda db, a: (actions.cancel_action(db, c.actor_from(a), a.code, a.reason), 0),
        "code",
        c.required("--reason"),
    )

    def overdue(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = actions.overdue_actions(db, a.as_of)
        return rows, 1 if rows else 0

    c.leaf(action, "overdue", "overdue actions (exit 1 when any)", overdue, c.required("--as-of"))
    c.leaf(
        action,
        "ageing",
        "open actions by age bucket",
        lambda db, a: (actions.action_ageing(db, a.as_of), 0),
        c.required("--as-of"),
    )
