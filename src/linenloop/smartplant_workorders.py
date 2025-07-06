"""Work orders generated from predictive-maintenance assessments.

Generation is gated on evidence: the model is evaluated live and a
work order is refused while the band is ``ok`` -- the plant does not
need another ticket saying nothing is wrong. Priority follows the
band (overdue critical, due high, watch normal), the estimate comes
from the model, and one open work order per model is the limit, so
a scheduled evaluation cannot flood the board with duplicates.

Completing a run-hours work order resets the model's service clock
to the counter's latest reading: the next interval is measured from
the service actually performed, not from when it was due.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import check_transition
from linenloop.smartplant_common import (
    WORK_ORDER_STATUSES,
    audit,
    create_row,
    get_row,
    list_rows,
    require_cents,
    stamp,
)
from linenloop.smartplant_maintenance import get_model
from linenloop.smartplant_predict import remaining_life

_SELECT = (
    "SELECT x.*, m.code AS machine_code, mo.code AS model_code"
    " FROM smartplant_work_orders x JOIN machines m ON m.id = x.machine_id"
    " LEFT JOIN smartplant_maintenance_models mo ON mo.id = x.model_id"
)
_TRANSITIONS = {
    "open": ("in_progress", "completed", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_PRIORITY_BY_BAND = {"overdue": "critical", "due": "high", "watch": "normal"}


@mutation
def generate_work_order(
    db: Database,
    actor: str,
    code: str,
    model_code: str,
    due_on: str,
    title: str = "",
) -> Row:
    """Generate a work order from a model's live evaluation."""
    code = v.require_code(code, "work order code")
    model = get_model(db, model_code)
    if model["status"] != "active":
        raise ValidationError(f"model {model_code} is {model['status']}")
    due = v.parse_date(due_on, "due date").isoformat()
    evaluation = remaining_life(db, model_code)
    band = str(evaluation["risk_band"])
    if band == "ok":
        raise ValidationError(f"model {model_code} evaluates ok; no work order is warranted")
    open_existing = db.query_one(
        "SELECT code FROM smartplant_work_orders WHERE model_id = ?"
        " AND status IN ('open', 'in_progress') ORDER BY code",
        (model["id"],),
    )
    if open_existing:
        raise ConflictError(
            f"model {model_code} already has open work order {open_existing['code']}"
        )
    create_row(
        db,
        actor,
        "smartplant_work_orders",
        "smartplant_work_order",
        "work order",
        {
            "code": code,
            "model_id": model["id"],
            "machine_id": model["machine_id"],
            "title": v.optional_text(title, "title")
            or f"Service {model['machine_code']} ({model['name']})",
            "priority": _PRIORITY_BY_BAND[band],
            "status": "open",
            "due_on": due,
            "estimated_cost_cents": int(model["estimated_cost_cents"]),
            "actual_cost_cents": 0,
            "generated_from": "model",
            "source_ref": model_code,
            "created_by": actor,
            "created_at": stamp(),
            "completed_by": "",
            "completed_on": "",
            "note": str(evaluation["recommendation"]),
        },
        {"code": code, "model": model_code, "risk_band": band},
    )
    row = get_work_order(db, code)
    row["risk_band"] = band
    row["remaining_hours"] = evaluation["remaining_hours"]
    return row


def get_work_order(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "work order")


def list_work_orders(
    db: Database, machine_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, WORK_ORDER_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.due_on, x.code",
        limit,
        ("m.code", machine_code),
        ("x.status", cleaned),
    )


@mutation
def set_work_order_status(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on_date: str = "",
    actual_cost_cents: int = 0,
    note: str = "",
) -> Row:
    """Start, complete or cancel a work order.

    Completion stamps the date and actual cost, and for a run-hours
    model resets its service baseline to the counter's latest good
    reading so the next interval starts at the service performed.
    """
    status = v.require_choice(status, WORK_ORDER_STATUSES, "status")
    row = get_work_order(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "work order", code)
    actual = require_cents(actual_cost_cents, "actual cost", 0)
    if status == "completed":
        if not on_date:
            raise ValidationError("completing a work order needs its completion date")
        completed_on = v.parse_date(on_date, "completion date").isoformat()
        db.execute(
            "UPDATE smartplant_work_orders SET status = ?, actual_cost_cents = ?,"
            " completed_by = ?, completed_on = ?, note = ? WHERE id = ?",
            (
                status,
                actual,
                actor,
                completed_on,
                v.optional_text(note, "note") or row["note"],
                row["id"],
            ),
        )
        if row["model_id"] is not None:
            model = get_model(db, str(row["model_code"]))
            if model["kind"] == "run_hours":
                latest = db.query_one(
                    "SELECT value_milli FROM smartplant_readings WHERE sensor_id = ?"
                    " AND quality = 'good' ORDER BY observed_at DESC LIMIT 1",
                    (model["sensor_id"],),
                )
                if latest is not None:
                    db.execute(
                        "UPDATE smartplant_maintenance_models"
                        " SET last_service_value_milli = ? WHERE id = ?",
                        (int(latest["value_milli"]), model["id"]),
                    )
    else:
        db.execute(
            "UPDATE smartplant_work_orders SET status = ?, note = ? WHERE id = ?",
            (status, v.optional_text(note, "note") or row["note"], row["id"]),
        )
    audit(
        db,
        actor,
        "smartplant_work_order.status",
        "smartplant_work_order",
        int(row["id"]),
        {"code": code, "from": row["status"], "to": status, "actual_cost_cents": actual},
    )
    return get_work_order(db, code)
