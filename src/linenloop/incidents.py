"""Incidents and near misses: report, investigate, learn, close.

A near miss is recorded with the same seriousness as an injury, because
it is the same failure with better luck. Closing requires an
investigation and a root cause, and -- checked by the corrective-action
module -- no open actions; an incident closed with actions outstanding
is paperwork, not safety.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.staff import get_staff

INCIDENT_KINDS = ("injury", "near_miss", "property_damage", "environmental", "vehicle", "other")
INCIDENT_SEVERITIES = ("minor", "moderate", "major", "critical")
INCIDENT_STATUSES = ("reported", "investigating", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("investigating",),
    "investigating": ("closed",),
    "closed": (),
}
_SELECT = (
    "SELECT i.*, p.code AS plant_code, s.code AS staff_code,"
    " (SELECT COUNT(*) FROM corrective_actions a WHERE a.incident_id = i.id"
    "   AND a.status NOT IN ('verified', 'cancelled')) AS open_actions"
    " FROM incidents i LEFT JOIN plants p ON p.id = i.plant_id"
    " LEFT JOIN staff s ON s.id = i.staff_id"
)


@mutation
def report_incident(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    severity: str,
    occurred_at: str,
    description: str,
    plant_code: str | None = None,
    staff_code: str | None = None,
    location: str = "",
) -> Row:
    code = v.require_code(code, "incident code")
    occurred = v.parse_moment(occurred_at, "occurred at")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    staff_id = int(get_staff(db, staff_code)["id"]) if staff_code else None
    ensure_new_code(db, "incidents", code, "incident")
    cursor = db.execute(
        "INSERT INTO incidents (code, kind, severity, plant_id, staff_id, occurred_at,"
        " location, description, reported_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_choice(kind, INCIDENT_KINDS, "kind"),
            v.require_choice(severity, INCIDENT_SEVERITIES, "severity"),
            plant_id,
            staff_id,
            occurred.isoformat(timespec="minutes"),
            v.optional_text(location, "location", 200),
            v.require_text(description, "description", 2000),
            actor,
            utc_now(),
        ),
    )
    incident_id = int(cursor.lastrowid or 0)
    db.audit(actor, "incident.report", "incident", incident_id, {"code": code, "kind": kind})
    return get_incident(db, code)


def get_incident(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE i.code = ?", code, "incident", "incident code")


def list_incidents(
    db: Database,
    status: str | None = None,
    severity: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, INCIDENT_STATUSES, "status")
    if severity is not None:
        severity = v.require_choice(severity, INCIDENT_SEVERITIES, "severity")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR i.status = ?) AND (? IS NULL OR i.severity = ?)"
        " AND (? IS NULL OR p.code = ?) ORDER BY i.occurred_at DESC LIMIT ?",
        (status, status, severity, severity, plant_code, plant_code, limit),
    )


@mutation
def investigate_incident(
    db: Database, actor: str, code: str, investigation: str, root_cause: str = ""
) -> Row:
    incident = get_incident(db, code)
    if incident["status"] == "closed":
        raise StateError(f"incident {code} is closed; its record is final")
    db.execute(
        "UPDATE incidents SET status = 'investigating', investigation = ?,"
        " root_cause = CASE WHEN ? != '' THEN ? ELSE root_cause END WHERE id = ?",
        (
            v.require_text(investigation, "investigation", 4000),
            v.optional_text(root_cause, "root cause", 1000),
            v.optional_text(root_cause, "root cause", 1000),
            incident["id"],
        ),
    )
    db.audit(actor, "incident.investigate", "incident", int(incident["id"]), {"code": code})
    return get_incident(db, code)


@mutation
def close_incident(db: Database, actor: str, code: str) -> Row:
    incident = get_incident(db, code)
    check_transition(str(incident["status"]), "closed", _TRANSITIONS, "incident", code)
    if not str(incident["investigation"]).strip():
        raise ConflictError(f"incident {code} has no investigation recorded")
    if not str(incident["root_cause"]).strip():
        raise ConflictError(f"incident {code} has no root cause recorded")
    if int(incident["open_actions"]) > 0:
        raise ConflictError(
            f"incident {code} still has {incident['open_actions']} open"
            " corrective action(s); verify or cancel them first"
        )
    db.execute(
        "UPDATE incidents SET status = 'closed', closed_at = ? WHERE id = ?",
        (utc_now(), incident["id"]),
    )
    db.audit(actor, "incident.close", "incident", int(incident["id"]), {"code": code})
    return get_incident(db, code)


def incident_rates(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Counts by kind and severity for a period, near misses included."""
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    if end < start:
        raise ConflictError("period end must not be before its start")
    return db.query(
        "SELECT kind, severity, COUNT(*) AS incidents,"
        " SUM(CASE WHEN status != 'closed' THEN 1 ELSE 0 END) AS open_incidents"
        " FROM incidents WHERE substr(occurred_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY kind, severity ORDER BY kind, severity",
        (start.isoformat(), end.isoformat()),
    )


def days_since_last_incident(db: Database, as_of: str, plant_code: str | None = None) -> Row:
    """The safety-board number, computed from records not a whiteboard."""
    on = v.parse_date(as_of, "as-of date")
    row = db.query_one(
        "SELECT MAX(substr(i.occurred_at, 1, 10)) AS last_on FROM incidents i"
        " LEFT JOIN plants p ON p.id = i.plant_id"
        " WHERE i.kind != 'near_miss' AND substr(i.occurred_at, 1, 10) <= ?"
        " AND (? IS NULL OR p.code = ?)",
        (on.isoformat(), plant_code, plant_code),
    )
    last = row["last_on"] if row else None
    days = None
    if last:
        days = (on - v.parse_date(str(last))).days
    return {
        "as_of": on.isoformat(),
        "plant_code": plant_code or "-",
        "last_incident_on": last,
        "days_since": days,
    }
