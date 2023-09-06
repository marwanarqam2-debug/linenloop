"""Anomaly detection on operational series with robust statistics.

Three detectors, each answering a slightly different question.
Median/MAD modified z-scores flag points far from the typical level
without letting the outliers themselves inflate the yardstick (the
failure mode of mean/std z-scores). IQR fences are the boxplot rule,
parameter-free and explainable to a plant manager. EWMA control
limits flag sustained drift -- a level shift no single point proves.
Every flag carries its score and a plain-language reason; a scan
with flags is a negative answer (CLI exit 1), not an error.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.analytics_series import Point, extract_series, parse_points
from linenloop.analytics_stats import (
    ewma_limits,
    ewma_series,
    iqr_fences,
    mad,
    median,
    modified_zscores,
    stdev,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded

METHODS = ("mad", "iqr", "ewma", "all")
MIN_POINTS = 5


def _flag(points: list[Point], index: int, score: float, reason: str) -> dict[str, Any]:
    point = points[index]
    return {
        "point_index": index,
        "point_label": point.label,
        "value": point.value,
        "score": round(score, 4),
        "direction": "high" if score > 0 else "low",
        "reason": reason,
    }


def _mad_flags(points: list[Point], threshold: float) -> tuple[list[dict[str, Any]], Row]:
    values = [point.value for point in points]
    centre, spread = median(values), mad(values)
    summary: Row = {"median": centre, "mad": spread, "threshold": threshold}
    if spread == 0:
        # Half the series sits on the median; any deviation is then
        # notable, but a z-score would be infinite. Flag deviations
        # with the raw distance and say why.
        return (
            [
                _flag(
                    points,
                    i,
                    value - centre,
                    f"value {value:g} deviates from a constant median {centre:g} (MAD is zero)",
                )
                for i, value in enumerate(values)
                if value != centre
            ],
            summary,
        )
    scores = modified_zscores(values)
    return (
        [
            _flag(
                points,
                i,
                score,
                f"modified z-score {score:.2f} exceeds {threshold:g} "
                f"(median {centre:g}, MAD {spread:g})",
            )
            for i, score in enumerate(scores)
            if abs(score) > threshold
        ],
        summary,
    )


def _iqr_flags(points: list[Point], k: float) -> tuple[list[dict[str, Any]], Row]:
    values = [point.value for point in points]
    fences = iqr_fences(values, k)
    summary: Row = {
        "q1": fences.q1,
        "median": fences.median,
        "q3": fences.q3,
        "iqr": fences.iqr,
        "lower_fence": fences.lower,
        "upper_fence": fences.upper,
        "k": k,
    }
    flags: list[dict[str, Any]] = []
    for i, value in enumerate(values):
        if value > fences.upper:
            score = (value - fences.upper) / fences.iqr if fences.iqr else value - fences.upper
            flags.append(
                _flag(
                    points,
                    i,
                    score,
                    f"value {value:g} above upper fence {fences.upper:g} "
                    f"(Q3 {fences.q3:g} + {k:g}*IQR {fences.iqr:g})",
                )
            )
        elif value < fences.lower:
            score = (value - fences.lower) / fences.iqr if fences.iqr else value - fences.lower
            flags.append(
                _flag(
                    points,
                    i,
                    score,
                    f"value {value:g} below lower fence {fences.lower:g} "
                    f"(Q1 {fences.q1:g} - {k:g}*IQR {fences.iqr:g})",
                )
            )
    return flags, summary


def _ewma_flags(points: list[Point], lam: float, width: float) -> tuple[list[dict[str, Any]], Row]:
    values = [point.value for point in points]
    centre = median(values)
    # Robust sigma from the MAD; fall back to the sample stdev, and
    # refuse a constant series rather than flagging nothing quietly.
    sigma = 1.4826 * mad(values)
    if sigma == 0:
        sigma = stdev(values)
    if sigma == 0:
        raise ValidationError("EWMA detection is undefined for a constant series")
    smoothed = ewma_series(values, lam)
    limits = ewma_limits(centre, sigma, lam, width, len(values))
    summary: Row = {
        "centre": centre,
        "sigma": round(sigma, 4),
        "lambda": lam,
        "width": width,
        "steady_state_margin": round(limits[-1][1] - centre, 4),
    }
    flags: list[dict[str, Any]] = []
    for i, (level, (lower, upper)) in enumerate(zip(smoothed, limits, strict=True)):
        if level > upper or level < lower:
            margin = upper - centre
            score = (level - centre) / margin * width if margin else 0.0
            side = "above upper" if level > upper else "below lower"
            flags.append(
                _flag(
                    points,
                    i,
                    score,
                    f"EWMA {level:.2f} {side} control limit "
                    f"{upper if level > upper else lower:.2f} "
                    f"(centre {centre:g}, lambda {lam:g})",
                )
            )
    return flags, summary


def detect(
    points: list[Point],
    method: str = "all",
    *,
    threshold: float = 3.5,
    fence_k: float = 1.5,
    lam: float = 0.3,
    width: float = 3.0,
) -> Row:
    """Run one detector (or all, merged by point) over labelled points."""
    method = v.require_choice(method, METHODS, "method")
    if len(points) < MIN_POINTS:
        raise ValidationError(
            f"anomaly detection needs at least {MIN_POINTS} points: {len(points)}"
        )
    if threshold <= 0 or fence_k <= 0 or width <= 0 or not 0.0 < lam <= 1.0:
        raise ValidationError("threshold, fence k and width must be positive; lambda in (0, 1]")
    detectors = {
        "mad": lambda: _mad_flags(points, threshold),
        "iqr": lambda: _iqr_flags(points, fence_k),
        "ewma": lambda: _ewma_flags(points, lam, width),
    }
    chosen = list(detectors) if method == "all" else [method]
    merged: dict[int, dict[str, Any]] = {}
    summaries: Row = {}
    for name in chosen:
        flags, summary = detectors[name]()
        summaries[name] = summary
        for flag in flags:
            existing = merged.get(int(flag["point_index"]))
            if existing is None:
                merged[int(flag["point_index"])] = {**flag, "methods": [name]}
            else:
                existing["methods"].append(name)
                existing["reason"] = f"{existing['reason']}; {flag['reason']}"
                if abs(float(flag["score"])) > abs(float(existing["score"])):
                    existing["score"] = flag["score"]
                    existing["direction"] = flag["direction"]
    flags = [merged[index] for index in sorted(merged)]
    values = [point.value for point in points]
    return {
        "method": method,
        "points_n": len(points),
        "flagged_n": len(flags),
        "flags": flags,
        "summary": {
            "median": median(values),
            "min": min(values),
            "max": max(values),
            "detectors": summaries,
        },
    }


@mutation
def scan_and_record(
    db: Database,
    actor: str,
    code: str,
    source: str,
    metric: str,
    points: list[Point],
    method: str = "all",
    **params: float,
) -> Row:
    """Persist a scan: run row plus one flag row per flagged point."""
    code = v.require_code(code, "anomaly run code")
    ensure_new_code(db, "anomaly_runs", code, "anomaly run code")
    result = detect(points, method, **params)
    cursor = db.execute(
        "INSERT INTO anomaly_runs (code, source, metric, method, points_n, flagged_n,"
        " actor, params, summary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            source,
            metric,
            result["method"],
            result["points_n"],
            result["flagged_n"],
            actor,
            json.dumps(params, sort_keys=True),
            json.dumps(result["summary"], sort_keys=True),
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for flag in result["flags"]:
        db.execute(
            "INSERT INTO anomaly_flags (run_id, point_index, point_label, value,"
            " score, direction, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                flag["point_index"],
                flag["point_label"],
                flag["value"],
                flag["score"],
                flag["direction"],
                flag["reason"],
            ),
        )
    db.audit(
        actor, "anomaly.scan", "anomaly_run", run_id, {"code": code, "flagged": result["flagged_n"]}
    )
    return {**get_anomaly_run(db, code), "flags": result["flags"]}


def scan_supplied(
    db: Database,
    actor: str,
    code: str | None,
    points_text: str,
    method: str = "all",
    **params: float,
) -> Row:
    points = parse_points(points_text)
    if code:
        return scan_and_record(db, actor, code, "supplied", "value", points, method, **params)
    return {"source": "supplied", "metric": "value", **detect(points, method, **params)}


def scan_extracted(
    db: Database,
    actor: str,
    code: str | None,
    source: str,
    metric: str,
    period_start: str,
    period_end: str,
    meter_code: str | None = None,
    method: str = "all",
    **params: float,
) -> Row:
    points = extract_series(db, source, metric, period_start, period_end, meter_code)
    label = f"{source}:{meter_code}" if meter_code else source
    if code:
        return scan_and_record(db, actor, code, label, metric, points, method, **params)
    return {"source": label, "metric": metric, **detect(points, method, **params)}


def get_anomaly_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT * FROM anomaly_runs WHERE code = ?",
        code,
        "anomaly run",
        "anomaly run code",
    )
    row["params"] = json.loads(str(row["params"]))
    row["summary"] = json.loads(str(row["summary"]))
    return row


def list_anomaly_runs(db: Database, limit: int = 500) -> list[Row]:
    rows = list_coded(db, "anomaly_runs", limit)
    for row in rows:
        row.pop("params", None)
        row.pop("summary", None)
    return rows


def anomaly_flags(db: Database, code: str) -> list[Row]:
    run = get_anomaly_run(db, code)
    return db.query(
        "SELECT point_index, point_label, value, score, direction, reason"
        " FROM anomaly_flags WHERE run_id = ? ORDER BY point_index",
        (run["id"],),
    )
