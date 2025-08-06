"""Condition-monitoring overview digest."""

from __future__ import annotations

from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.records import sum_query
from linenloop.smartplant_calibrations import calibration_due
from linenloop.smartplant_common import moment_text, parse_moment
from linenloop.smartplant_maintenance import list_models
from linenloop.smartplant_predict import remaining_life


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
    wo = (
        "SELECT COUNT(*) AS total FROM smartplant_work_orders"
        " WHERE status IN ('open', 'in_progress')"
    )
    open_work_orders = sum_query(db, wo, ())
    overdue_work_orders = sum_query(db, wo + " AND due_on <> '' AND due_on < ?", (as_of_date,))
    return {
        "as_of": moment_text(moment),
        "sensors_by_status": sensors_by_status,
        "sensor_count": sum(sensors_by_status.values()),
        "readings": sum_query(db, "SELECT COUNT(*) AS total FROM smartplant_readings", ()),
        "suspect_readings": sum_query(
            db, "SELECT COUNT(*) AS total FROM smartplant_readings WHERE quality = 'suspect'", ()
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
