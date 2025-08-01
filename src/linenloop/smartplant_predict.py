"""Model evaluation: remaining life, assessments and the overview.

Threshold, trend (exact least-squares slope, rounded once into
milli-units per day, projected to the threshold) and run-hours rules
evaluate as documented in :mod:`linenloop.smartplant_maintenance`.
``remaining_life`` is live, ``assess_model`` freezes one evaluation
as a coded record, ``overview`` digests the whole layer. A model
with no good readings cannot be assessed.
"""

from __future__ import annotations

from datetime import timedelta
from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.smartplant_calibrations import calibration_due
from linenloop.smartplant_common import (
    ceil_div,
    create_row,
    get_row,
    moment_text,
    parse_moment,
    round_div,
    stamp,
)
from linenloop.smartplant_maintenance import get_model, list_models
from linenloop.smartplant_sensors import get_sensor

_ASSESSMENT_SELECT = (
    "SELECT x.*, mo.code AS model_code, m.code AS machine_code"
    " FROM smartplant_assessments x"
    " JOIN smartplant_maintenance_models mo ON mo.id = x.model_id"
    " JOIN machines m ON m.id = mo.machine_id"
)
_MAX_CROSSING_SECONDS = 100 * 365 * 86_400


def _good_readings(db: Database, sensor_id: int, limit: int | None = None) -> list[Row]:
    if limit is None:
        return db.query(
            "SELECT observed_at, value_milli FROM smartplant_readings"
            " WHERE sensor_id = ? AND quality = 'good' ORDER BY observed_at",
            (sensor_id,),
        )
    rows = db.query(
        "SELECT observed_at, value_milli FROM smartplant_readings"
        " WHERE sensor_id = ? AND quality = 'good' ORDER BY observed_at DESC LIMIT ?",
        (sensor_id, limit),
    )
    return list(reversed(rows))


def _breached(value: int, direction: str, threshold: int) -> bool:
    return value >= threshold if direction == "above" else value <= threshold


def _evaluate(db: Database, model: Row) -> dict[str, object]:
    """One live evaluation; shared by assess (persist) and remaining-life."""
    sensor = get_sensor(db, str(model["sensor_code"]))
    kind = str(model["kind"])
    direction = str(model["direction"])
    threshold = int(model["threshold_milli"])
    warn = int(model["warn_remaining_hours"])
    window = int(model["window_samples"]) if kind == "trend" else None
    readings = _good_readings(db, int(model["sensor_id"]), window)
    if not readings:
        raise ValidationError(
            f"model {model['code']} has no good readings from {model['sensor_code']} to assess"
        )
    if kind == "trend" and len(readings) < 3:
        raise ValidationError(
            f"trend model {model['code']} needs at least 3 good readings, has {len(readings)}"
        )
    current = int(readings[-1]["value_milli"])
    latest_at = parse_moment(str(readings[-1]["observed_at"]), "observed_at")
    result: dict[str, object] = {
        "model_code": model["code"],
        "machine_code": model["machine_code"],
        "sensor_code": model["sensor_code"],
        "kind": kind,
        "current_value_milli": current,
        "latest_reading_at": moment_text(latest_at),
        "sample_count": len(readings),
        "slope_milli_per_day": 0,
        "remaining_hours": None,
        "predicted_crossing_at": "",
    }
    if kind == "run_hours":
        since_service = current - int(model["last_service_value_milli"])
        remaining_milli = int(model["service_interval_hours"]) * 1000 - since_service
        remaining_hours = (
            ceil_div(remaining_milli, 1000)
            if remaining_milli > 0
            else -ceil_div(-remaining_milli, 1000)
        )
        band = (
            "overdue"
            if remaining_milli <= 0
            else "due"
            if remaining_hours <= warn
            else "watch"
            if remaining_hours <= 2 * warn
            else "ok"
        )
        result.update(
            risk_band=band,
            remaining_hours=remaining_hours,
            remaining_milli_hours=remaining_milli,
            recommendation=(
                f"service due in {remaining_hours} run-hours"
                if remaining_milli > 0
                else f"service overdue by {-remaining_hours} run-hours"
            ),
        )
        if int(model["rated_life_hours"]):
            life_milli = int(model["rated_life_hours"]) * 1000 - current
            result["life_remaining_hours"] = (
                ceil_div(life_milli, 1000) if life_milli > 0 else -ceil_div(-life_milli, 1000)
            )
        return result
    if kind == "threshold":
        span = (
            threshold - int(sensor["min_value_milli"])
            if direction == "above"
            else int(sensor["max_value_milli"]) - threshold
        )
        distance = threshold - current if direction == "above" else current - threshold
        if _breached(current, direction, threshold):
            overshoot = -distance
            band = "overdue" if span > 0 and overshoot * 10 > span else "due"
        elif span > 0 and distance * 10 <= span:
            band = "watch"
        else:
            band = "ok"
        result.update(
            risk_band=band,
            recommendation=(
                f"latest {current} milli-{sensor['unit']} against threshold {threshold}"
                f" ({direction}): {band}"
            ),
        )
        return result
    # Trend: exact least squares, x in seconds from the first sample.
    first_at = parse_moment(str(readings[0]["observed_at"]), "observed_at")
    xs = [
        int((parse_moment(str(row["observed_at"]), "observed_at") - first_at).total_seconds())
        for row in readings
    ]
    ys = [int(row["value_milli"]) for row in readings]
    count = len(ys)
    sum_x, sum_y = sum(xs), sum(ys)
    sxx = count * sum(x * x for x in xs) - sum_x * sum_x
    if sxx == 0:
        raise ValidationError(f"trend model {model['code']} samples share one instant")
    slope = Fraction(count * sum(x * y for x, y in zip(xs, ys, strict=True)) - sum_x * sum_y, sxx)
    slope_per_day = round_div(slope.numerator * 86_400, slope.denominator)
    result["slope_milli_per_day"] = slope_per_day
    if _breached(current, direction, threshold):
        result.update(
            risk_band="overdue",
            remaining_hours=0,
            predicted_crossing_at=moment_text(latest_at),
            recommendation=f"already at/past threshold {threshold}; trend {slope_per_day}/day",
        )
        return result
    gap = threshold - current if direction == "above" else current - threshold
    toward = slope if direction == "above" else -slope
    if toward <= 0:
        result.update(
            risk_band="ok",
            recommendation=f"trend {slope_per_day} milli-{sensor['unit']}/day moves"
            f" away from threshold {threshold}",
        )
        return result
    seconds = ceil_div(gap * toward.denominator, toward.numerator)
    remaining_hours = ceil_div(seconds, 3600)
    band = "due" if remaining_hours <= warn else "watch" if remaining_hours <= 2 * warn else "ok"
    crossing = (
        moment_text(latest_at + timedelta(seconds=seconds))
        if seconds <= _MAX_CROSSING_SECONDS
        else ""
    )
    result.update(
        risk_band=band,
        remaining_hours=remaining_hours,
        predicted_crossing_at=crossing,
        recommendation=(
            f"trend {slope_per_day} milli-{sensor['unit']}/day reaches threshold"
            f" {threshold} in about {remaining_hours} hours"
        ),
    )
    return result


def remaining_life(db: Database, model_code: str) -> dict[str, object]:
    """Live remaining-life evaluation; ``needs_attention`` exits 1 in the CLI."""
    result = _evaluate(db, get_model(db, model_code))
    result["needs_attention"] = result["risk_band"] in ("due", "overdue")
    return result


@mutation
def assess_model(db: Database, actor: str, code: str, model_code: str, assessed_at: str) -> Row:
    """Freeze one evaluation as a coded assessment record."""
    code = v.require_code(code, "assessment code")
    model = get_model(db, model_code)
    if model["status"] != "active":
        raise ValidationError(f"model {model_code} is {model['status']}; assess an active model")
    assessed = parse_moment(assessed_at, "assessed at")
    result = _evaluate(db, model)
    create_row(
        db,
        actor,
        "smartplant_assessments",
        "smartplant_assessment",
        "assessment",
        {
            "code": code,
            "model_id": model["id"],
            "assessed_at": moment_text(assessed),
            "current_value_milli": result["current_value_milli"],
            "slope_milli_per_day": result["slope_milli_per_day"],
            "sample_count": result["sample_count"],
            "risk_band": result["risk_band"],
            "remaining_hours": result["remaining_hours"],
            "predicted_crossing_at": result["predicted_crossing_at"],
            "recommendation": result["recommendation"],
            "actor": actor,
            "created_at": stamp(),
        },
        {"code": code, "model": model_code, "risk_band": result["risk_band"]},
    )
    row = get_row(db, _ASSESSMENT_SELECT, code, "assessment")
    row["needs_attention"] = result["risk_band"] in ("due", "overdue")
    return row


def list_assessments(db: Database, model_code: str, limit: int = 500) -> list[Row]:
    model = get_model(db, model_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        f"{_ASSESSMENT_SELECT} WHERE x.model_id = ? ORDER BY x.assessed_at, x.code LIMIT ?",
        (model["id"], limit),
    )


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def _grouped(db: Database, sql: str) -> dict[str, int]:
    return {str(row["k"]): int(row["n"]) for row in db.query(sql)}


def overview(db: Database, as_of: str) -> dict[str, object]:
    """Condition-monitoring digest as of a stated moment.

    ``has_issues`` (open critical alert, overdue work order or
    calibration, due/overdue model) is the CLI's negative answer.
    Models with no data count as ``unknown``, never assumed ok.
    """
    moment = parse_moment(as_of, "as of")
    as_of_date = moment.date().isoformat()
    sensors_by_status = _grouped(
        db, "SELECT status AS k, COUNT(*) AS n FROM smartplant_sensors GROUP BY status"
    )
    alerts_by_severity = _grouped(
        db,
        "SELECT severity AS k, COUNT(*) AS n FROM smartplant_alerts"
        " WHERE status IN ('open', 'acknowledged') GROUP BY severity",
    )
    due = calibration_due(db, as_of_date)
    bands = {"ok": 0, "watch": 0, "due": 0, "overdue": 0, "unknown": 0}
    for model in list_models(db, status="active", limit=10_000):
        try:
            band = str(remaining_life(db, str(model["code"]))["risk_band"])
        except ValidationError:
            band = "unknown"
        bands[band] += 1
    wo = "SELECT COUNT(*) AS n FROM smartplant_work_orders WHERE status IN ('open', 'in_progress')"
    open_work_orders = _count(db, wo)
    overdue_work_orders = _count(db, wo + " AND due_on <> '' AND due_on < ?", (as_of_date,))
    return {
        "as_of": moment_text(moment),
        "sensors_by_status": sensors_by_status,
        "sensor_count": sum(sensors_by_status.values()),
        "readings": _count(db, "SELECT COUNT(*) AS n FROM smartplant_readings"),
        "suspect_readings": _count(
            db, "SELECT COUNT(*) AS n FROM smartplant_readings WHERE quality = 'suspect'"
        ),
        "calibration_due_count": due["due_count"],
        "calibration_unknown_count": due["unknown_count"],
        "open_alerts_by_severity": alerts_by_severity,
        "models_by_risk_band": bands,
        "open_work_orders": open_work_orders,
        "overdue_work_orders": overdue_work_orders,
        "latest_import": db.query_one(
            "SELECT code, status, rows_imported, rows_failed, created_at"
            " FROM smartplant_import_batches ORDER BY id DESC LIMIT 1"
        ),
        "has_issues": bool(
            alerts_by_severity.get("critical", 0)
            or overdue_work_orders
            or due["due_count"]
            or bands["due"]
            or bands["overdue"]
        ),
    }
