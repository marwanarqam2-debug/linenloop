"""Predictive maintenance models: threshold, trend and run-hours rules.

Three honest rule kinds, no black box:

* ``threshold`` -- the latest good reading against a limit, with a
  watch band inside the last tenth of the plausible span;
* ``trend`` -- an exact least-squares slope over the last
  ``window_samples`` good readings (rational arithmetic in Python
  integers, rounded once into milli-units per day), projected to
  the threshold to estimate remaining hours and the crossing moment;
* ``run_hours`` -- a run-hours counter sensor against a service
  interval since the last recorded service, optionally also against
  a rated life.

An assessment freezes one evaluation as a coded record with its
risk band (``ok``/``watch``/``due``/``overdue``), remaining-life
estimate and a plain-language recommendation naming the rule that
produced it. ``remaining_life`` runs the same evaluation live
without persisting. A model with no good readings cannot be
assessed -- absence of data is refused, not averaged into a guess.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.machines import get_machine
from linenloop.smartplant_common import (
    COMPARATORS,
    MODEL_KINDS,
    create_row,
    get_row,
    list_rows,
    require_cents,
    require_milli,
    stamp,
)
from linenloop.smartplant_sensors import get_sensor

_MODEL_SELECT = (
    "SELECT x.*, m.code AS machine_code, s.code AS sensor_code, s.unit AS unit"
    " FROM smartplant_maintenance_models x JOIN machines m ON m.id = x.machine_id"
    " LEFT JOIN smartplant_sensors s ON s.id = x.sensor_id"
)


@mutation
def add_model(
    db: Database,
    actor: str,
    code: str,
    machine_code: str,
    name: str,
    kind: str,
    sensor_code: str = "",
    direction: str = "above",
    threshold_milli: int = 0,
    window_samples: int = 0,
    rated_life_hours: int = 0,
    service_interval_hours: int = 0,
    warn_remaining_hours: int = 0,
    last_service_value_milli: int = 0,
    estimated_cost_cents: int = 0,
) -> Row:
    """Define a maintenance model; each kind states its own inputs."""
    code = v.require_code(code, "maintenance model code")
    kind = v.require_choice(kind, MODEL_KINDS, "model kind")
    direction = v.require_choice(direction, COMPARATORS, "direction")
    machine = get_machine(db, machine_code)
    if not sensor_code:
        raise ValidationError(f"a {kind} model needs a sensor")
    sensor = get_sensor(db, sensor_code)
    if sensor["status"] == "retired":
        raise ValidationError(f"sensor {sensor_code} is retired; models need a live sensor")
    if sensor["machine_id"] is not None and int(sensor["machine_id"]) != int(machine["id"]):
        raise ValidationError(
            f"sensor {sensor_code} watches machine {sensor['machine_code']}, not {machine_code}"
        )
    if int(sensor["plant_id"]) != int(machine["plant_id"]):
        raise ValidationError(f"sensor {sensor_code} is not at {machine_code}'s plant")
    threshold = require_milli(threshold_milli, "threshold")
    window = v.require_strict_int(window_samples, "window samples", 0, 100_000)
    rated = v.require_strict_int(rated_life_hours, "rated life hours", 0, 10_000_000)
    interval = v.require_strict_int(service_interval_hours, "service interval hours", 0, 10_000_000)
    warn = v.require_strict_int(warn_remaining_hours, "warn remaining hours", 0, 1_000_000)
    last_service = require_milli(last_service_value_milli, "last service value")
    if kind in ("threshold", "trend") and (
        threshold < int(sensor["min_value_milli"]) or threshold > int(sensor["max_value_milli"])
    ):
        raise ValidationError(f"threshold {threshold} outside plausible range for {sensor_code}")
    if kind == "trend":
        if window < 3:
            raise ValidationError("a trend model needs a window of at least 3 samples")
        if warn <= 0:
            raise ValidationError("a trend model needs warn-remaining-hours above zero")
    if kind == "run_hours":
        if sensor["kind"] != "run_hours":
            raise ValidationError(
                f"a run_hours model needs a run_hours sensor, {sensor_code} is {sensor['kind']}"
            )
        if interval <= 0:
            raise ValidationError("a run_hours model needs a service interval above zero")
        if rated and rated < interval:
            raise ValidationError("rated life must be at least the service interval")
        if last_service < 0:
            raise ValidationError("last service value must not be negative")
    create_row(
        db,
        actor,
        "smartplant_maintenance_models",
        "smartplant_model",
        "maintenance model",
        {
            "code": code,
            "machine_id": machine["id"],
            "sensor_id": sensor["id"],
            "name": v.require_text(name, "name"),
            "kind": kind,
            "direction": direction,
            "threshold_milli": threshold,
            "window_samples": window,
            "rated_life_hours": rated,
            "service_interval_hours": interval,
            "warn_remaining_hours": warn,
            "last_service_value_milli": last_service,
            "estimated_cost_cents": require_cents(estimated_cost_cents, "estimated cost", 0),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": kind, "machine": machine_code},
    )
    return get_model(db, code)


def get_model(db: Database, code: str) -> Row:
    return get_row(db, _MODEL_SELECT, code, "maintenance model")


def list_models(
    db: Database, machine_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ("active", "disabled"))
    return list_rows(
        db, _MODEL_SELECT, "x.code", limit, ("m.code", machine_code), ("x.status", cleaned)
    )
