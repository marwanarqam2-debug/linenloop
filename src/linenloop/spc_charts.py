"""Control charts: Phase I baselines, frozen limits, monitoring.

A chart watches one characteristic of one process. Variables
charts take subgroups of a fixed size (size one is an
individuals chart); p-charts take defect counts over inspected
quantities. Subgroups first accumulate as a Phase I baseline;
freezing -- a second-person act, because limits set by the
person who will be judged by them are not limits -- computes
the centre line and sigma from the baseline in exact arithmetic
(pooled within-subgroup variance, or overall variance for
individuals) and stores the limits as integers. Monitoring
subgroups are then judged by the Nelson rules in
:mod:`linenloop.spc_rules` and every firing rule is stored as a
signal row against the subgroup that fired it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_common import (
    process_code,
    require_count,
    require_milli,
    stamp,
)
from linenloop.spc_gauges import require_usable_gauge

CHART_KINDS = ("variables", "p")
CHART_STATUSES = ("draft", "baseline", "active", "suspended", "closed")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("baseline", "closed"),
    "baseline": ("closed",),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
MIN_BASELINE_SUBGROUPS = 5

_SELECT = (
    "SELECT x.*, g.code AS gauge_code FROM spc_charts x LEFT JOIN spc_gauges g ON g.id = x.gauge_id"
)


@mutation
def add_chart(
    db: Database,
    actor: str,
    code: str,
    name: str,
    process: str,
    characteristic: str,
    unit: str,
    chart_kind: str = "variables",
    subgroup_size: int = 5,
    gauge_code: str = "",
    lsl_milli: int | None = None,
    usl_milli: int | None = None,
    target_milli: int = 0,
) -> Row:
    code = v.require_code(code, "chart code")
    kind = v.require_choice(chart_kind, CHART_KINDS, "chart kind")
    size = require_count(subgroup_size, "subgroup size", 1, 100)
    if (lsl_milli is None) != (usl_milli is None):
        raise ValidationError("specification limits come as a pair: both LSL and USL or neither")
    lsl = require_milli(lsl_milli, "LSL milli") if lsl_milli is not None else 0
    usl = require_milli(usl_milli, "USL milli") if usl_milli is not None else 0
    if lsl_milli is not None and usl <= lsl:
        raise ValidationError(f"USL {usl} milli must exceed LSL {lsl} milli")
    gauge_id: int | None = None
    if gauge_code:
        gauge_id = int(require_usable_gauge(db, gauge_code)["id"])
    create_coded(
        db,
        actor,
        "spc_charts",
        "spc_chart",
        "control chart",
        {
            "code": code,
            "name": v.require_text(name, "chart name"),
            "process_code": process_code(process),
            "characteristic": v.require_text(characteristic, "characteristic"),
            "unit": v.require_text(unit, "unit", 40),
            "chart_kind": kind,
            "subgroup_size": size,
            "gauge_id": gauge_id,
            "has_spec": 1 if lsl_milli is not None else 0,
            "lsl_milli": lsl,
            "usl_milli": usl,
            "target_milli": require_milli(target_milli, "target milli"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_chart(db, code)


def get_chart(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "control chart")


def list_charts(
    db: Database,
    process: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHART_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.process_code, x.code",
        limit,
        ("x.process_code", process or None),
        ("x.status", cleaned),
    )


def chart_detail(db: Database, code: str) -> Row:
    """One chart with its subgroups and signals nested."""
    chart = get_chart(db, code)
    subgroups = db.query(
        "SELECT * FROM spc_subgroups WHERE chart_id = ? ORDER BY seq", (chart["id"],)
    )
    signals = db.query(
        "SELECT s.*, g.seq AS subgroup_seq FROM spc_signals s"
        " JOIN spc_subgroups g ON g.id = s.subgroup_id"
        " WHERE s.chart_id = ? ORDER BY g.seq, s.rule",
        (chart["id"],),
    )
    return {**chart, "subgroups": subgroups, "signals": signals}


@mutation
def set_chart_status(db: Database, actor: str, code: str, status: str) -> Row:
    chart = get_chart(db, code)
    move_status(db, actor, "spc_charts", "spc_chart", "control chart", chart, status, TRANSITIONS)
    return get_chart(db, code)
