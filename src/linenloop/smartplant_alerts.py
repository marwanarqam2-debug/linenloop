"""Threshold alert rules and their evaluation over telemetry.

A rule watches one sensor: when ``sustain_samples`` consecutive good
readings breach the comparator against the threshold, an alert is
raised at the sustaining reading. Consecutive means consecutive --
a gap longer than twice the nominal sample interval breaks the run,
because three breaches spread over a silent weekend are not a
sustained condition. Suspect readings neither breach nor sustain.

Evaluation is idempotent: alerts are unique by (rule, triggered_at),
so re-evaluating the same window creates nothing new, and late
readings that complete a run in the past raise their alert with the
historical trigger time. Alerts are acknowledged and resolved by
named operators; nothing auto-resolves, because a value returning
inside the threshold is not proof anyone looked.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.records import check_transition, record_status_change
from linenloop.smartplant_common import (
    ALERT_STATUSES,
    COMPARATORS,
    SEVERITIES,
    audit,
    create_row,
    get_row,
    list_rows,
    moment_text,
    parse_moment,
    require_milli,
    stamp,
)
from linenloop.smartplant_sensors import get_sensor

_RULE_SELECT = (
    "SELECT x.*, s.code AS sensor_code, s.unit AS unit FROM smartplant_alert_rules x"
    " JOIN smartplant_sensors s ON s.id = x.sensor_id"
)
_ALERT_SELECT = (
    "SELECT x.*, r.code AS rule_code, s.code AS sensor_code, s.unit AS unit"
    " FROM smartplant_alerts x JOIN smartplant_alert_rules r ON r.id = x.rule_id"
    " JOIN smartplant_sensors s ON s.id = x.sensor_id"
)
_RULE_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("disabled",), "disabled": ("active",)}
_ALERT_TRANSITIONS = {
    "open": ("acknowledged", "resolved"),
    "acknowledged": ("resolved",),
    "resolved": (),
}


@mutation
def add_rule(
    db: Database,
    actor: str,
    code: str,
    sensor_code: str,
    name: str,
    comparator: str,
    threshold_milli: int,
    sustain_samples: int = 1,
    severity: str = "warning",
) -> Row:
    """Define a threshold rule; the threshold must be reachable data."""
    code = v.require_code(code, "alert rule code")
    sensor = get_sensor(db, sensor_code)
    if sensor["status"] == "retired":
        raise ValidationError(f"sensor {sensor_code} is retired; rules need a live sensor")
    threshold = require_milli(threshold_milli, "threshold")
    if threshold < int(sensor["min_value_milli"]) or threshold > int(sensor["max_value_milli"]):
        raise ValidationError(
            f"threshold {threshold} milli-{sensor['unit']} outside plausible range"
            f" {sensor['min_value_milli']}..{sensor['max_value_milli']} for {sensor_code};"
            " it could never fire"
        )
    create_row(
        db,
        actor,
        "smartplant_alert_rules",
        "smartplant_alert_rule",
        "alert rule",
        {
            "code": code,
            "sensor_id": sensor["id"],
            "name": v.require_text(name, "name"),
            "comparator": v.require_choice(comparator, COMPARATORS, "comparator"),
            "threshold_milli": threshold,
            "sustain_samples": v.require_strict_int(sustain_samples, "sustain samples", 1, 10_000),
            "severity": v.require_choice(severity, SEVERITIES, "severity"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "sensor": sensor_code},
    )
    return get_row(db, _RULE_SELECT, code, "alert rule")


def list_rules(
    db: Database, sensor_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ("active", "disabled"))
    return list_rows(
        db, _RULE_SELECT, "x.code", limit, ("s.code", sensor_code), ("x.status", cleaned)
    )


@mutation
def set_rule_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, ("active", "disabled"), "status")
    row = get_row(db, _RULE_SELECT, code, "alert rule")
    check_transition(str(row["status"]), status, _RULE_TRANSITIONS, "alert rule", code)
    record_status_change(
        db, actor, "smartplant_alert_rules", "smartplant_alert_rule", code, row, status
    )
    return get_row(db, _RULE_SELECT, code, "alert rule")


def _breaches(value: int, comparator: str, threshold: int) -> bool:
    return value > threshold if comparator == "above" else value < threshold


@mutation
def evaluate_alerts(
    db: Database, actor: str, sensor_code: str = "", up_to: str = ""
) -> dict[str, object]:
    """Evaluate active rules; create alerts for sustained breaches.

    ``has_new_alerts`` is the CLI's negative answer. Existing alerts
    for the same rule and trigger instant are left untouched, so
    evaluation can run on a schedule without duplicating.
    """
    filters: list[tuple[str, object]] = [("x.status", "active")]
    if sensor_code:
        get_sensor(db, sensor_code)  # typed not-found for a typo'd sensor
        filters.append(("s.code", sensor_code))
    rules = list_rows(db, _RULE_SELECT, "x.code", 10_000, *filters)
    bound = moment_text(parse_moment(up_to, "up to")) if up_to else None
    created: list[dict[str, object]] = []
    for rule in rules:
        sensor = get_sensor(db, str(rule["sensor_code"]))
        interval = int(sensor["sample_interval_seconds"])
        readings = db.query(
            "SELECT observed_at, value_milli FROM smartplant_readings"
            " WHERE sensor_id = ? AND quality = 'good'"
            " AND (? IS NULL OR observed_at <= ?) ORDER BY observed_at",
            (rule["sensor_id"], bound, bound),
        )
        run = 0
        previous_at = None
        for reading in readings:
            at = parse_moment(str(reading["observed_at"]), "observed_at")
            if previous_at is not None and (at - previous_at).total_seconds() > 2 * interval:
                run = 0
            previous_at = at
            if not _breaches(
                int(reading["value_milli"]),
                str(rule["comparator"]),
                int(rule["threshold_milli"]),
            ):
                run = 0
                continue
            run += 1
            if run < int(rule["sustain_samples"]):
                continue
            run = 0  # one alert per sustained run, not per extra sample
            triggered_at = str(reading["observed_at"])
            exists = db.query_one(
                "SELECT id FROM smartplant_alerts WHERE rule_id = ? AND triggered_at = ?",
                (rule["id"], triggered_at),
            )
            if exists:
                continue
            compact = triggered_at.replace("-", "").replace(":", "").replace("T", "")
            code = f"AL{rule['id']}-{compact}"
            create_row(
                db,
                actor,
                "smartplant_alerts",
                "smartplant_alert",
                "alert",
                {
                    "code": code,
                    "rule_id": rule["id"],
                    "sensor_id": rule["sensor_id"],
                    "triggered_at": triggered_at,
                    "value_milli": int(reading["value_milli"]),
                    "threshold_milli": int(rule["threshold_milli"]),
                    "severity": rule["severity"],
                    "status": "open",
                    "acknowledged_by": "",
                    "acknowledged_at": "",
                    "resolved_by": "",
                    "resolved_at": "",
                    "note": "",
                    "created_at": stamp(),
                },
                {"code": code, "rule": rule["code"], "triggered_at": triggered_at},
            )
            created.append(
                {
                    "code": code,
                    "rule_code": rule["code"],
                    "sensor_code": rule["sensor_code"],
                    "triggered_at": triggered_at,
                    "value_milli": int(reading["value_milli"]),
                    "severity": rule["severity"],
                }
            )
    audit(
        db,
        actor,
        "smartplant_alert.evaluate",
        "smartplant_alert",
        None,
        {"rules": len(rules), "created": len(created)},
    )
    return {
        "rules_evaluated": len(rules),
        "created": created,
        "created_count": len(created),
        "has_new_alerts": bool(created),
    }


def list_alerts(
    db: Database, status: str | None = None, severity: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ALERT_STATUSES)
    cleaned_severity = v.require_choice(severity, SEVERITIES, "severity") if severity else None
    return list_rows(
        db,
        _ALERT_SELECT,
        "x.triggered_at, x.code",
        limit,
        ("x.status", cleaned),
        ("x.severity", cleaned_severity),
    )


@mutation
def set_alert_status(
    db: Database, actor: str, code: str, status: str, at: str = "", note: str = ""
) -> Row:
    """Acknowledge or resolve an alert, stamping who and when."""
    status = v.require_choice(status, ALERT_STATUSES, "status")
    row = get_row(db, _ALERT_SELECT, code, "alert")
    check_transition(str(row["status"]), status, _ALERT_TRANSITIONS, "alert", code)
    when = moment_text(parse_moment(at, "at")) if at else stamp()
    if status == "acknowledged":
        db.execute(
            "UPDATE smartplant_alerts SET status = ?, acknowledged_by = ?,"
            " acknowledged_at = ?, note = ? WHERE id = ?",
            (status, actor, when, v.optional_text(note, "note") or row["note"], row["id"]),
        )
    else:
        db.execute(
            "UPDATE smartplant_alerts SET status = ?, resolved_by = ?,"
            " resolved_at = ?, note = ? WHERE id = ?",
            (status, actor, when, v.optional_text(note, "note") or row["note"], row["id"]),
        )
    audit(
        db,
        actor,
        "smartplant_alert.status",
        "smartplant_alert",
        int(row["id"]),
        {"code": code, "from": row["status"], "to": status},
    )
    return get_row(db, _ALERT_SELECT, code, "alert")
