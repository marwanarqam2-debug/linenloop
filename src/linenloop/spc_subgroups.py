"""Subgroup intake and Phase I freezing for control charts.

Split from :mod:`linenloop.spc_charts` at the seam the workflow
already observes: defining a chart there, feeding and freezing
it here. Baseline subgroups accumulate unjudged; freezing is a
second-person act that computes centre and sigma from the
baseline in exact arithmetic and stores integer limits;
monitoring subgroups are judged by the Nelson rules and every
firing rule is stored as a signal row.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import audit_row, move_status
from linenloop.spc_charts import MIN_BASELINE_SUBGROUPS, TRANSITIONS, get_chart
from linenloop.spc_common import (
    insert_child_row,
    pooled_var_frac,
    ratio_bps,
    require_count,
    require_milli,
    require_second_person,
    round_div,
    round_fraction,
    round_scaled_sqrt,
    sample_var_frac,
)
from linenloop.spc_gauges import get_gauge
from linenloop.spc_rules import evaluate_rules, p_chart_signals


def _subgroups(db: Database, chart_id: int, phase: str | None = None) -> list[Row]:
    if phase is None:
        return db.query("SELECT * FROM spc_subgroups WHERE chart_id = ? ORDER BY seq", (chart_id,))
    return db.query(
        "SELECT * FROM spc_subgroups WHERE chart_id = ? AND phase = ? ORDER BY seq",
        (chart_id, phase),
    )


def _readings(db: Database, subgroup_id: int) -> list[int]:
    rows = db.query(
        "SELECT value_milli FROM spc_subgroup_readings WHERE subgroup_id = ? ORDER BY position",
        (subgroup_id,),
    )
    return [int(row["value_milli"]) for row in rows]


def _next_seq(db: Database, chart_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(MAX(seq), 0) AS n FROM spc_subgroups WHERE chart_id = ?",
        (chart_id,),
    )
    return int(row["n"]) + 1 if row else 1


def _record_subgroup(
    db: Database, actor: str, chart: Row, taken_on: str, values: dict[str, object]
) -> Row:
    phase = "baseline" if chart["status"] == "baseline" else "monitoring"
    subgroup_id = insert_child_row(
        db,
        "spc_subgroups",
        {
            "chart_id": int(chart["id"]),
            "seq": _next_seq(db, int(chart["id"])),
            "taken_on": taken_on,
            "phase": phase,
            **values,
        },
    )
    audit_row(
        db,
        actor,
        "spc_chart.subgroup",
        "spc_chart",
        int(chart["id"]),
        {"code": str(chart["code"]), "phase": phase, "taken_on": taken_on},
    )
    row = db.query_one("SELECT * FROM spc_subgroups WHERE id = ?", (subgroup_id,))
    if row is None:  # pragma: no cover - insert just succeeded
        raise StateError("subgroup vanished after insert")
    return row


def _store_signals(db: Database, chart: Row, subgroup: Row, fired: list[tuple[str, str]]) -> Row:
    for rule, side in fired:
        insert_child_row(
            db,
            "spc_signals",
            {
                "chart_id": int(chart["id"]),
                "subgroup_id": int(subgroup["id"]),
                "rule": rule,
                "side": side,
                "detail": f"seq {subgroup['seq']} on {subgroup['taken_on']}",
            },
        )
    if fired:
        db.execute(
            "UPDATE spc_subgroups SET signal_count = ? WHERE id = ?",
            (len(fired), subgroup["id"]),
        )
    row = db.query_one("SELECT * FROM spc_subgroups WHERE id = ?", (subgroup["id"],))
    if row is None:  # pragma: no cover - insert just succeeded
        raise StateError("subgroup vanished after insert")
    return {**row, "chart_code": str(chart["code"]), "signals": [rule for rule, _side in fired]}


def _require_collecting(chart: Row, code: str) -> None:
    if chart["status"] not in ("baseline", "active"):
        raise StateError(
            f"chart {code} is {chart['status']}; subgroups need a baseline or active chart"
        )


@mutation
def add_subgroup(db: Database, actor: str, code: str, taken_on: str, readings: list[int]) -> Row:
    """Add one variables subgroup; monitoring points are rule-judged."""
    day = v.parse_date(taken_on, "taken on").isoformat()
    chart = get_chart(db, code)
    _require_collecting(chart, code)
    if chart["chart_kind"] != "variables":
        raise ValidationError(f"chart {code} is a p-chart; record defects and inspected")
    cleaned = [require_milli(value, "reading milli") for value in readings]
    if len(cleaned) != int(chart["subgroup_size"]):
        raise ValidationError(
            f"chart {code} takes subgroups of {chart['subgroup_size']}; got {len(cleaned)} readings"
        )
    subgroup = _record_subgroup(
        db,
        actor,
        chart,
        day,
        {
            "sample_count": len(cleaned),
            "sum_milli": sum(cleaned),
            "mean_milli": round_div(sum(cleaned), len(cleaned)),
            "range_milli": max(cleaned) - min(cleaned),
        },
    )
    for position, value in enumerate(cleaned, start=1):
        insert_child_row(
            db,
            "spc_subgroup_readings",
            {"subgroup_id": int(subgroup["id"]), "position": position, "value_milli": value},
        )
    if subgroup["phase"] != "monitoring":
        return {**subgroup, "chart_code": code, "signals": []}
    monitoring = _subgroups(db, int(chart["id"]), "monitoring")
    means = [Fraction(int(row["sum_milli"]), int(row["sample_count"])) for row in monitoring]
    fired = evaluate_rules(means, int(chart["center_milli"]), int(chart["sigma_mean_milli"]))
    return _store_signals(db, chart, subgroup, fired)


@mutation
def add_p_subgroup(
    db: Database, actor: str, code: str, taken_on: str, defects: int, inspected: int
) -> Row:
    """Add one p-chart subgroup; monitoring points are limit-judged."""
    day = v.parse_date(taken_on, "taken on").isoformat()
    chart = get_chart(db, code)
    _require_collecting(chart, code)
    if chart["chart_kind"] != "p":
        raise ValidationError(f"chart {code} is a variables chart; record readings")
    inspected = require_count(inspected, "inspected", 1)
    defects = require_count(defects, "defects", 0, inspected)
    subgroup = _record_subgroup(
        db,
        actor,
        chart,
        day,
        {
            "sample_count": inspected,
            "defects": defects,
            "defect_bps": ratio_bps(defects, inspected),
        },
    )
    if subgroup["phase"] != "monitoring":
        return {**subgroup, "chart_code": code, "signals": []}
    monitoring = _subgroups(db, int(chart["id"]), "monitoring")
    points = [(int(row["defects"]), int(row["sample_count"])) for row in monitoring]
    fired = p_chart_signals(
        points, int(chart["baseline_defects"]), int(chart["baseline_inspected"])
    )
    return _store_signals(db, chart, subgroup, fired)


@mutation
def freeze_chart(db: Database, actor: str, code: str, on: str) -> Row:
    """Freeze Phase I limits from the baseline; second person only."""
    day = v.parse_date(on, "frozen on").isoformat()
    chart = get_chart(db, code)
    if chart["status"] != "baseline":
        raise StateError(f"chart {code} is {chart['status']}; freezing needs a baseline")
    require_second_person(actor, str(chart["created_by"]), f"chart {code} freeze")
    if chart["gauge_code"]:
        gauge = get_gauge(db, str(chart["gauge_code"]))
        if gauge["status"] != "active":
            raise ConflictError(
                f"gauge {chart['gauge_code']} is {gauge['status']};"
                " limits cannot freeze on a quarantined gauge"
            )
    baseline = _subgroups(db, int(chart["id"]), "baseline")
    if len(baseline) < MIN_BASELINE_SUBGROUPS:
        raise StateError(
            f"chart {code} has {len(baseline)} baseline subgroups;"
            f" freezing needs at least {MIN_BASELINE_SUBGROUPS}"
        )
    if chart["chart_kind"] == "p":
        defects = sum(int(row["defects"]) for row in baseline)
        inspected = sum(int(row["sample_count"]) for row in baseline)
        if inspected == 0 or defects == inspected:
            raise StateError(f"chart {code} baseline is degenerate; limits would be useless")
        db.execute(
            "UPDATE spc_charts SET center_bps = ?, baseline_subgroups = ?,"
            " baseline_defects = ?, baseline_inspected = ? WHERE id = ?",
            (ratio_bps(defects, inspected), len(baseline), defects, inspected, chart["id"]),
        )
    else:
        groups = [_readings(db, int(row["id"])) for row in baseline]
        flat = [value for group in groups for value in group]
        variance = (
            pooled_var_frac(groups) if int(chart["subgroup_size"]) > 1 else sample_var_frac(flat)
        )
        if variance == 0:
            raise StateError(f"chart {code} baseline has zero variation; sigma is undefined")
        center = round_fraction(Fraction(sum(flat), len(flat)))
        sigma = round_scaled_sqrt(Fraction(1), variance)
        sigma_mean = round_scaled_sqrt(Fraction(1), variance / int(chart["subgroup_size"]))
        if sigma_mean == 0:
            raise StateError(f"chart {code} sigma of the mean rounds to zero; widen the unit")
        db.execute(
            "UPDATE spc_charts SET center_milli = ?, sigma_milli = ?,"
            " sigma_mean_milli = ?, ucl_milli = ?, lcl_milli = ?,"
            " baseline_subgroups = ? WHERE id = ?",
            (
                center,
                sigma,
                sigma_mean,
                center + 3 * sigma_mean,
                center - 3 * sigma_mean,
                len(baseline),
                chart["id"],
            ),
        )
    fresh = get_chart(db, code)
    move_status(
        db,
        actor,
        "spc_charts",
        "spc_chart",
        "control chart",
        fresh,
        "active",
        {**TRANSITIONS, "baseline": ("active", "closed")},
        extra={"frozen_on": day, "frozen_by": actor},
    )
    return get_chart(db, code)
