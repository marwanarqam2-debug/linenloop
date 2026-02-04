"""Bias and linearity studies against reference standards.

Gauge R&R asks whether a gauge repeats; bias asks whether it
tells the truth. Reference standards spanning the operating
range are measured repeatedly: the bias at each level is the
mean reading minus the reference, and linearity is the slope of
bias against reference -- a gauge that reads high at the top of
its range and low at the bottom distorts every chart drawn with
it, however repeatable it is. The least-squares slope and
intercept are exact fractions; stored slope is basis points of
unity (10000 is a perfect 1.0000), intercept and biases are
milli-units, and the verdict bands mirror the R&R ones: bias
and linearity each within 10% of tolerance acceptable, within
30% marginal, beyond that unacceptable. Without a stated
tolerance the study reports its numbers with no verdict band
to hide behind -- ``unrated``.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, move_status
from linenloop.spc_common import (
    insert_child_row,
    mean_frac,
    require_count,
    require_milli,
    round_div,
    round_fraction,
    stamp,
)
from linenloop.spc_gauges import require_usable_gauge

BIAS_STATUSES = ("collecting", "analysed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "collecting": ("analysed",),
    "analysed": (),
}

_SELECT = (
    "SELECT x.*, g.code AS gauge_code FROM spc_bias_studies x"
    " JOIN spc_gauges g ON g.id = x.gauge_id"
)


def bias_analysis(levels: dict[int, list[int]], tolerance_milli: int) -> dict[str, int | str]:
    """Slope, intercept, worst bias and linearity, computed exactly.

    Pure function of the level readings, so tests and health
    checks can recompute what storage holds.
    """
    if len(levels) < 3:
        raise ValidationError("bias and linearity need at least three reference levels")
    if any(len(values) < 2 for values in levels.values()):
        raise ValidationError("each reference level needs at least two readings")
    points = [(reference, value) for reference, values in levels.items() for value in values]
    n = len(points)
    mean_x = Fraction(sum(x for x, _y in points), n)
    mean_y = Fraction(sum(y for _x, y in points), n)
    sxx = sum((Fraction(x) - mean_x) ** 2 for x, _y in points)
    sxy = sum((Fraction(x) - mean_x) * (Fraction(y) - mean_y) for x, y in points)
    if sxx == 0:
        raise ValidationError("reference levels must span a range")
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    biases = {reference: mean_frac(values) - reference for reference, values in levels.items()}
    max_abs_bias = max(abs(bias) for bias in biases.values())
    span = max(levels) - min(levels)
    linearity = abs(slope - 1) * span
    if tolerance_milli:
        max_bias_bps = round_fraction(max_abs_bias * 10000 / tolerance_milli)
        linearity_bps = round_fraction(linearity * 10000 / tolerance_milli)
        worst = max(max_bias_bps, linearity_bps)
        verdict = "acceptable" if worst <= 1000 else "marginal" if worst <= 3000 else "unacceptable"
    else:
        max_bias_bps = 0
        linearity_bps = 0
        verdict = "unrated"
    return {
        "level_count": len(levels),
        "reading_count": n,
        "slope_bps": round_fraction(slope * 10000),
        "intercept_milli": round_fraction(intercept),
        "max_abs_bias_milli": round_fraction(max_abs_bias),
        "max_bias_bps": max_bias_bps,
        "linearity_milli": round_fraction(linearity),
        "linearity_bps": linearity_bps,
        "verdict": verdict,
    }


@mutation
def add_bias_study(
    db: Database,
    actor: str,
    code: str,
    name: str,
    gauge_code: str,
    characteristic: str,
    studied_on: str,
    tolerance_milli: int = 0,
) -> Row:
    code = v.require_code(code, "bias study code")
    day = v.parse_date(studied_on, "studied on").isoformat()
    gauge = require_usable_gauge(db, gauge_code)
    create_coded(
        db,
        actor,
        "spc_bias_studies",
        "spc_bias_study",
        "bias study",
        {
            "code": code,
            "name": v.require_text(name, "study name"),
            "gauge_id": int(gauge["id"]),
            "characteristic": v.require_text(characteristic, "characteristic"),
            "tolerance_milli": require_milli(tolerance_milli, "tolerance milli", 0),
            "studied_on": day,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_bias_study(db, code)


def get_bias_study(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "bias study")


@mutation
def add_bias_readings(
    db: Database, actor: str, code: str, readings: list[tuple[int, int, int]]
) -> Row:
    """Add ``(reference_milli, trial_no, value_milli)`` rows."""
    study = get_bias_study(db, code)
    if study["status"] != "collecting":
        raise StateError(f"bias study {code} is {study['status']}; readings are closed")
    if not readings:
        raise ValidationError("at least one reading is required")
    for reference, trial_no, value in readings:
        reference = require_milli(reference, "reference milli")
        trial = require_count(trial_no, "trial number", 1, 100)
        existing = db.query_one(
            "SELECT id FROM spc_bias_readings WHERE study_id = ?"
            " AND reference_milli = ? AND trial_no = ?",
            (study["id"], reference, trial),
        )
        if existing:
            raise ConflictError(
                f"bias study {code} already has reference {reference} trial {trial}"
            )
        insert_child_row(
            db,
            "spc_bias_readings",
            {
                "study_id": int(study["id"]),
                "reference_milli": reference,
                "trial_no": trial,
                "value_milli": require_milli(value, "reading milli"),
            },
        )
    return get_bias_study(db, code)


@mutation
def analyse_bias(db: Database, actor: str, code: str, on: str) -> Row:
    """Compute bias and linearity; closes the readings."""
    day = v.parse_date(on, "analysed on").isoformat()
    study = get_bias_study(db, code)
    if study["status"] != "collecting":
        raise StateError(f"bias study {code} is {study['status']}; it cannot be re-analysed")
    rows = db.query(
        "SELECT reference_milli, value_milli FROM spc_bias_readings"
        " WHERE study_id = ? ORDER BY reference_milli, trial_no",
        (study["id"],),
    )
    levels: dict[int, list[int]] = {}
    for row in rows:
        levels.setdefault(int(row["reference_milli"]), []).append(int(row["value_milli"]))
    analysis = bias_analysis(levels, int(study["tolerance_milli"]))
    db.execute(
        "UPDATE spc_bias_studies SET level_count = ?, reading_count = ?,"
        " slope_bps = ?, intercept_milli = ?, max_abs_bias_milli = ?,"
        " max_bias_bps = ?, linearity_milli = ?, linearity_bps = ?,"
        " verdict = ? WHERE id = ?",
        (
            analysis["level_count"],
            analysis["reading_count"],
            analysis["slope_bps"],
            analysis["intercept_milli"],
            analysis["max_abs_bias_milli"],
            analysis["max_bias_bps"],
            analysis["linearity_milli"],
            analysis["linearity_bps"],
            analysis["verdict"],
            study["id"],
        ),
    )
    fresh = get_bias_study(db, code)
    move_status(
        db,
        actor,
        "spc_bias_studies",
        "spc_bias_study",
        "bias study",
        fresh,
        "analysed",
        _TRANSITIONS,
        extra={"analysed_by": actor, "analysed_on": day},
    )
    return get_bias_study(db, code)


def level_biases(db: Database, code: str) -> list[Row]:
    """Per-level mean bias for one study, reference order."""
    study = get_bias_study(db, code)
    rows = db.query(
        "SELECT reference_milli, COUNT(*) AS n, SUM(value_milli) AS total"
        " FROM spc_bias_readings WHERE study_id = ?"
        " GROUP BY reference_milli ORDER BY reference_milli",
        (study["id"],),
    )
    return [
        {
            "reference_milli": int(row["reference_milli"]),
            "readings": int(row["n"]),
            "mean_milli": round_div(int(row["total"]), int(row["n"])),
            "bias_milli": round_div(int(row["total"]), int(row["n"])) - int(row["reference_milli"]),
        }
        for row in rows
    ]
