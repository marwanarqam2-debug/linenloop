"""SPC command group: gauges, charts, capability, gauge R&R.

Measurements are integer milli-units and ratios basis points,
named so (``--resolution-milli``, ``--lsl-milli``), because a
control limit must be reproducible exactly from the command
line. Exit 1 is the negative answer: a subgroup that fires a
Nelson rule, a calibration report with an overdue gauge, a
capability study that is not capable, a gauge R&R verdict that
is not acceptable. Dates decisions depend on are explicit
flags; nothing reads the clock. Bias studies, supplier audits
and scorecards, nonconformances and the overview live in
:mod:`linenloop.cli.spc_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    spc_capability,
    spc_charts,
    spc_gauges,
    spc_msa,
    spc_subgroups,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.spc_ops import register_ops
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.spc_common import parse_readings

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ga, ch, sg, cp, ms = spc_gauges, spc_charts, spc_subgroups, spc_capability, spc_msa


def _cal_due(db: Database, a: Args) -> Result:
    rows = ga.calibration_due(db, a.as_of, within_days=a.within_days)
    return rows, 1 if any(row["overdue"] for row in rows) else 0


def _chart_add(db: Database, a: Args) -> Result:
    result = ch.add_chart(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.process,
        a.characteristic,
        a.unit,
        chart_kind=a.kind,
        subgroup_size=a.subgroup_size,
        gauge_code=a.gauge or "",
        lsl_milli=a.lsl_milli,
        usl_milli=a.usl_milli,
        target_milli=a.target_milli,
    )
    return result, 0


def _subgroup_add(db: Database, a: Args) -> Result:
    if a.readings:
        result = sg.add_subgroup(
            db, c.actor_from(a), a.chart, a.taken_on, parse_readings(a.readings)
        )
    elif a.inspected is not None and a.defects is not None:
        result = sg.add_p_subgroup(db, c.actor_from(a), a.chart, a.taken_on, a.defects, a.inspected)
    else:
        raise ValidationError(
            "subgroup-add needs --readings for a variables chart"
            " or --defects and --inspected for a p-chart"
        )
    return result, 1 if int(result["signal_count"]) > 0 else 0


def _capability_add(db: Database, a: Args) -> Result:
    if a.chart:
        result = cp.add_capability_from_chart(
            db,
            c.actor_from(a),
            a.code,
            a.name,
            a.chart,
            a.period_start,
            a.period_end,
            a.studied_on,
        )
    elif a.readings:
        if not a.process or a.lsl_milli is None or a.usl_milli is None:
            raise ValidationError(
                "capability-add from readings needs --process, --lsl-milli and --usl-milli"
            )
        groups = [parse_readings(part) for part in a.readings.split(";") if part.strip()]
        result = cp.add_capability(
            db,
            c.actor_from(a),
            a.code,
            a.name,
            a.process,
            a.lsl_milli,
            a.usl_milli,
            a.studied_on,
            groups,
        )
    else:
        raise ValidationError(
            "capability-add needs --readings (subgroups split by ';')"
            " or --chart with --period-start and --period-end"
        )
    return result, 0 if result["verdict"] == "capable" else 1


def _msa_analyse(db: Database, a: Args) -> Result:
    result = ms.analyse_msa(db, c.actor_from(a), a.code, a.on)
    return result, 0 if result["verdict"] == "acceptable" else 1


def _msa_reading(db: Database, a: Args) -> Result:
    result = ms.add_msa_readings(
        db, c.actor_from(a), a.study, [(a.part, a.operator, a.trial, a.value_milli)]
    )
    return result, 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "spc",
        "statistical process control, measurement systems and supplier quality",
    )
    c.register_table(
        group,
        {
            "gauge-add": (
                "register a gauge with resolution and tolerance in milli-units",
                call(
                    ga.add_gauge,
                    "code",
                    "name",
                    "kind",
                    "serial_no",
                    "resolution_milli",
                    actor=True,
                    kw={"tolerance_milli": "tolerance_milli"},
                ),
                c.spec(
                    "code! name! kind! serial-no! resolution-milli:int!",
                    "tolerance-milli:int=0",
                ),
            ),
            "gauge-list": (
                "gauges by status",
                call(ga.list_gauges, "status", "limit"),
                c.spec("status @limit"),
            ),
            "gauge-status": (
                "quarantine, reinstate or retire a gauge",
                call(ga.set_gauge_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "cal-add": (
                "record a calibration certificate against a gauge",
                call(
                    ga.add_calibration,
                    "code",
                    "gauge",
                    "cert_no",
                    "lab",
                    "calibrated_on",
                    "due_on",
                    actor=True,
                    kw={
                        "as_found_error_milli": "as_found_milli",
                        "as_left_error_milli": "as_left_milli",
                        "uncertainty_milli": "uncertainty_milli",
                        "result": "result",
                        "cost_cents": "cost_cents",
                        "msa_study_code": "msa_study",
                    },
                ),
                c.spec(
                    "code! gauge! cert-no! lab! calibrated-on! due-on!",
                    "as-found-milli:int=0 as-left-milli:int=0 uncertainty-milli:int=0",
                    "result:default=pass cost-cents:int=0 msa-study:default=",
                ),
            ),
            "cal-list": (
                "calibration certificates by gauge",
                call(ga.list_calibrations, "gauge", "limit"),
                c.spec("gauge @limit"),
            ),
            "cal-due": (
                "gauges overdue or due soon (exit 1 when any overdue)",
                _cal_due,
                c.spec("as-of! within-days:int=30"),
            ),
            "chart-add": (
                "define a variables or p control chart",
                _chart_add,
                c.spec(
                    "code! name! process! characteristic! unit!",
                    "kind:default=variables subgroup-size:int=5 gauge",
                    "lsl-milli:int usl-milli:int target-milli:int=0",
                ),
            ),
            "chart-list": (
                "control charts by process and status",
                call(ch.list_charts, "process", "status", "limit"),
                c.spec("process status @limit"),
            ),
            "chart-show": (
                "one chart with subgroups and signals",
                call(ch.chart_detail, "code"),
                c.spec("=code"),
            ),
            "chart-status": (
                "start the baseline, suspend, resume or close a chart",
                call(ch.set_chart_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "subgroup-add": (
                "add a subgroup (exit 1 when a Nelson rule fires)",
                _subgroup_add,
                c.spec(
                    "chart! taken-on! readings defects:int inspected:int",
                ),
            ),
            "chart-freeze": (
                "freeze Phase I limits from the baseline (second person)",
                call(sg.freeze_chart, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "capability-add": (
                "record a capability study (exit 1 when not capable)",
                _capability_add,
                c.spec(
                    "code! name! studied-on! process readings chart",
                    "period-start period-end lsl-milli:int usl-milli:int",
                ),
            ),
            "capability-list": (
                "capability studies by process and status",
                call(cp.list_studies, "process", "status", "limit"),
                c.spec("process status @limit"),
            ),
            "capability-approve": (
                "approve a capability study (second person)",
                call(cp.approve_study, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "msa-add": (
                "open a gauge R&R study against a gauge",
                call(
                    ms.add_msa_study,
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
            "msa-reading-add": (
                "add one part/operator/trial reading to a gauge R&R study",
                _msa_reading,
                c.spec("study! part:int! operator! trial:int! value-milli:int!"),
            ),
            "msa-analyse": (
                "analyse a gauge R&R study (exit 1 when not acceptable)",
                _msa_analyse,
                c.spec("=code on!"),
            ),
            "msa-list": (
                "gauge R&R studies by status",
                call(ms.list_msa_studies, "status", "limit"),
                c.spec("status @limit"),
            ),
            "msa-approve": (
                "approve a gauge R&R study (second person)",
                call(ms.approve_msa, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
        },
    )
    register_ops(group)
