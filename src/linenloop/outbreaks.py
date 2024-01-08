"""Infection outbreak declaration and the response checklist.

Declaring an outbreak generates the response actions its severity
demands, each due at a derived time. An enhanced protocol named
at declaration activates in the same transaction. One open
outbreak per ward; an existing incident may be linked."""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.healthcare_common import (
    SEVERITIES,
    WARD_TYPES,
    checked_moment,
    insert_row,
    moment_text,
    parse_moment_text,
    require_count,
    resolve_hospital,
)
from linenloop.incidents import get_incident
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.ward_protocols import activate_protocol_for_outbreak, get_protocol

PATHOGEN_KINDS = ("bacterial", "viral", "fungal", "parasitic", "unknown")
OUTBREAK_STATUSES = ("declared", "contained", "cleared", "closed")
ACTION_KINDS = (
    "ward_notification",
    "enhanced_laundry",
    "quarantine_stock",
    "extra_collection",
    "theatre_review",
    "compliance_audit",
    "clearance_review",
)
# kind -> hours after declaration by which it falls due.
_ACTION_DUE_HOURS = {
    "ward_notification": 2,
    "enhanced_laundry": 4,
    "quarantine_stock": 8,
    "extra_collection": 24,
    "theatre_review": 12,
    "compliance_audit": 48,
}
_SELECT = (
    "SELECT o.*, cu.code AS customer_code, s.code AS site_code,"
    " i.code AS incident_code, p.code AS enhanced_protocol_code,"
    " (SELECT COUNT(*) FROM outbreak_actions a WHERE a.outbreak_id = o.id"
    "   AND a.status = 'pending') AS pending_actions,"
    " (SELECT COUNT(*) FROM outbreak_actions a WHERE a.outbreak_id = o.id)"
    "   AS action_count,"
    " (SELECT COALESCE(SUM(a.cost_cents), 0) FROM outbreak_actions a"
    "   WHERE a.outbreak_id = o.id) AS action_cost_cents,"
    " (SELECT COALESCE(SUM(q.total_value_cents), 0) FROM stock_quarantines q"
    "   WHERE q.outbreak_id = o.id AND q.status = 'quarantined')"
    "   AS quarantined_value_cents"
    " FROM outbreaks o JOIN customers cu ON cu.id = o.customer_id"
    " LEFT JOIN customer_sites s ON s.id = o.site_id"
    " LEFT JOIN incidents i ON i.id = o.incident_id"
    " LEFT JOIN ward_protocols p ON p.id = o.enhanced_protocol_id"
)


def get_outbreak(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE o.code = ?", code, "outbreak", "outbreak code")


def list_outbreaks(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, OUTBREAK_STATUSES)
    severity = v.require_choice(severity, SEVERITIES, "severity") if severity else None
    return list_select(
        db,
        _SELECT,
        "o.declared_at DESC, o.code",
        limit,
        ("cu.code", customer_code),
        ("o.status", status),
        ("o.severity", severity),
    )


def list_outbreak_actions(db: Database, outbreak_code: str) -> list[Row]:
    outbreak = get_outbreak(db, outbreak_code)
    return db.query(
        "SELECT a.*, o.code AS outbreak_code FROM outbreak_actions a"
        " JOIN outbreaks o ON o.id = a.outbreak_id"
        " WHERE a.outbreak_id = ? ORDER BY a.due_at, a.kind",
        (outbreak["id"],),
    )


def _check_enhanced_protocol(
    db: Database,
    protocol_code: str,
    customer_id: int,
    site_id: int | None,
    ward_type: str,
) -> Row:
    protocol = get_protocol(db, protocol_code)
    if not protocol["enhanced"]:
        raise ConflictError(f"protocol {protocol_code} is not an enhanced protocol")
    if int(protocol["customer_id"]) != customer_id or protocol["ward_type"] != ward_type:
        raise ConflictError(f"protocol {protocol_code} does not govern this customer and ward")
    if (
        protocol["site_id"] is not None
        and site_id is not None
        and (int(protocol["site_id"]) != site_id)
    ):
        raise ConflictError(f"protocol {protocol_code} governs a different site")
    return protocol


@mutation
def declare_outbreak(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    ward_type: str,
    pathogen_kind: str,
    severity: str,
    declared_at: str,
    site_code: str | None = None,
    organism: str = "",
    incident_code: str | None = None,
    enhanced_protocol_code: str | None = None,
    min_clearance_days: int = 7,
    required_clearance_checks: int = 2,
) -> Row:
    """Declare an outbreak and generate its response checklist."""
    code = v.require_code(code, "outbreak code")
    ward = v.require_choice(ward_type, WARD_TYPES, "ward type")
    kind = v.require_choice(pathogen_kind, PATHOGEN_KINDS, "pathogen kind")
    severity = v.require_choice(severity, SEVERITIES, "severity")
    declared = parse_moment_text(declared_at, "declared at")
    customer, site = resolve_hospital(db, customer_code, site_code)
    site_id = int(site["id"]) if site else None
    clash = db.query_one(
        "SELECT code FROM outbreaks WHERE customer_id = ?"
        " AND COALESCE(site_id, 0) = COALESCE(?, 0) AND ward_type = ?"
        " AND status IN ('declared', 'contained')",
        (customer["id"], site_id, ward),
    )
    if clash:
        raise ConflictError(f"outbreak {clash['code']} is already open for this ward")
    incident_id = None
    if incident_code:
        incident = get_incident(db, incident_code)
        if incident["status"] == "closed":
            raise StateError(f"incident {incident_code} is closed")
        incident_id = int(incident["id"])
    protocol = None
    if enhanced_protocol_code:
        protocol = _check_enhanced_protocol(
            db, enhanced_protocol_code, int(customer["id"]), site_id, ward
        )
    ensure_new_code(db, "outbreaks", code, "outbreak")
    outbreak_id = insert_row(
        db,
        "outbreaks",
        {
            "code": code,
            "customer_id": int(customer["id"]),
            "site_id": site_id,
            "ward_type": ward,
            "pathogen_kind": kind,
            "organism": v.optional_text(organism, "organism", 200),
            "severity": severity,
            "declared_by": actor,
            "declared_at": moment_text(declared),
            "incident_id": incident_id,
            "min_clearance_days": require_count(min_clearance_days, "min clearance days", 0, 365),
            "required_clearance_checks": require_count(
                required_clearance_checks, "required clearance checks", 0, 100
            ),
            "created_at": utc_now(),
        },
    )
    kinds = [k for k in ACTION_KINDS if k != "theatre_review" or severity == "critical"]
    for action_kind in kinds:
        if action_kind == "clearance_review":
            due = declared + timedelta(days=int(min_clearance_days))
        else:
            due = declared + timedelta(hours=_ACTION_DUE_HOURS[action_kind])
        insert_row(
            db,
            "outbreak_actions",
            {
                "outbreak_id": outbreak_id,
                "kind": action_kind,
                "due_at": moment_text(due),
                "status": "done"
                if (action_kind == "enhanced_laundry" and protocol is not None)
                else "pending",
                "done_at": moment_text(declared)
                if (action_kind == "enhanced_laundry" and protocol is not None)
                else None,
                "done_by": actor
                if (action_kind == "enhanced_laundry" and protocol is not None)
                else "",
            },
        )
    if protocol is not None:
        activate_protocol_for_outbreak(db, actor, enhanced_protocol_code or "")
        db.execute(
            "UPDATE outbreaks SET enhanced_protocol_id = ?, enhanced_activated_at = ? WHERE id = ?",
            (protocol["id"], moment_text(declared), outbreak_id),
        )
    db.audit(
        actor,
        "outbreak.declare",
        "outbreak",
        outbreak_id,
        {"code": code, "severity": severity, "ward_type": ward},
    )
    return get_outbreak(db, code)


def overdue_outbreak_actions(db: Database, as_of: str) -> list[Row]:
    """Pending response actions past due, worst first."""
    moment = checked_moment(as_of, "as of")
    return db.query(
        "SELECT a.*, o.code AS outbreak_code, o.severity,"
        " cu.code AS customer_code"
        " FROM outbreak_actions a JOIN outbreaks o ON o.id = a.outbreak_id"
        " JOIN customers cu ON cu.id = o.customer_id"
        " WHERE a.status = 'pending' AND a.due_at < ?"
        " AND o.status IN ('declared', 'contained')"
        " ORDER BY a.due_at, o.code",
        (moment,),
    )
