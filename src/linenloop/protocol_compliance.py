"""Compliance checks: a delivery or wash batch judged by a protocol.

Findings derive from records via compliance_rules; scoring is
declared basis-point arithmetic (critical 4000, major 1500, minor
500) and any critical or major finding fails the check. Critical
findings cannot be closed by the checker who raised them.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.compliance_rules import (
    Finding,
    batch_findings,
    delivery_findings,
    resolve_outbreak_finding,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.healthcare_common import (
    checked_moment,
    count_rows,
    insert_row,
    update_row,
)
from linenloop.laundry import get_batch
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.ward_protocols import get_protocol

CHECK_RESULTS = ("pass", "fail")
CHECK_STATUSES = ("open", "closed")
FINDING_SEVERITIES = ("minor", "major", "critical")
FINDING_STATUSES = ("open", "resolved", "accepted")
_SEVERITY_WEIGHT = {"critical": 4000, "major": 1500, "minor": 500}
_SELECT = (
    "SELECT c.*, p.code AS protocol_code, p.ward_type, p.enhanced,"
    " cu.code AS customer_code, d.code AS delivery_code,"
    " b.code AS wash_batch_code, o.code AS outbreak_code,"
    " (SELECT COUNT(*) FROM compliance_findings f WHERE f.check_id = c.id"
    "   AND f.status = 'open') AS open_findings,"
    " (SELECT COUNT(*) FROM compliance_findings f WHERE f.check_id = c.id"
    "   AND f.status = 'open' AND f.severity = 'critical') AS open_critical"
    " FROM compliance_checks c"
    " JOIN ward_protocols p ON p.id = c.protocol_id"
    " JOIN customers cu ON cu.id = p.customer_id"
    " LEFT JOIN deliveries d ON d.id = c.delivery_id"
    " LEFT JOIN wash_batches b ON b.id = c.wash_batch_id"
    " LEFT JOIN outbreaks o ON o.id = c.outbreak_id"
)


@mutation
def run_compliance_check(
    db: Database,
    actor: str,
    code: str,
    protocol_code: str,
    checked_at: str,
    delivery_code: str | None = None,
    wash_batch_code: str | None = None,
    outbreak_code: str | None = None,
    notes: str = "",
) -> Row:
    """Judge evidence against an active protocol and record findings."""
    code = v.require_code(code, "check code")
    if not delivery_code and not wash_batch_code:
        raise ValidationError("a compliance check needs a delivery and/or a wash batch")
    protocol = get_protocol(db, protocol_code)
    if protocol["status"] != "active":
        raise StateError(f"protocol {protocol_code} is {protocol['status']}, not active")
    findings: list[Finding] = []
    checked_quantity = 0
    noncompliant = 0
    delivery_id = None
    batch_id = None
    if delivery_code:
        delivery = get_delivery(db, delivery_code)
        if delivery["status"] != "delivered":
            raise StateError(
                f"delivery {delivery_code} is {delivery['status']};"
                " compliance judges delivered work"
            )
        if delivery["customer_code"] != protocol["customer_code"]:
            raise ConflictError(
                f"delivery {delivery_code} serves {delivery['customer_code']},"
                f" protocol {protocol_code} governs {protocol['customer_code']}"
            )
        delivery_id = int(delivery["id"])
        found, checked, short = delivery_findings(db, protocol, delivery)
        findings.extend(found)
        checked_quantity += checked
        noncompliant += short
    if wash_batch_code:
        batch = get_batch(db, wash_batch_code)
        if batch["status"] not in ("done", "failed"):
            raise StateError(
                f"wash batch {wash_batch_code} is {batch['status']};"
                " compliance judges finished batches"
            )
        batch_id = int(batch["id"])
        found, pieces = batch_findings(protocol, batch)
        findings.extend(found)
        checked_quantity += pieces
    outbreak, outbreak_findings = resolve_outbreak_finding(db, protocol, outbreak_code)
    findings.extend(outbreak_findings)
    # One finding per (rule, item): damaged lines for one item on both
    # kinds would otherwise collide on the unique key.
    unique: dict[tuple[str, int | None], Finding] = {}
    for finding in findings:
        unique.setdefault((finding.rule, finding.item_id), finding)
    findings = list(unique.values())
    score = max(0, 10000 - sum(_SEVERITY_WEIGHT[f.severity] for f in findings))
    result = "fail" if any(f.severity in ("critical", "major") for f in findings) else "pass"
    ensure_new_code(db, "compliance_checks", code, "compliance check")
    check_id = insert_row(
        db,
        "compliance_checks",
        {
            "code": code,
            "protocol_id": int(protocol["id"]),
            "delivery_id": delivery_id,
            "wash_batch_id": batch_id,
            "outbreak_id": int(outbreak["id"]) if outbreak and outbreak_code else None,
            "checked_at": checked_moment(checked_at, "checked at"),
            "checked_by": actor,
            "result": result,
            "status": "open" if findings else "closed",
            "score_bps": score,
            "checked_quantity": checked_quantity,
            "noncompliant_quantity": noncompliant,
            "notes": v.optional_text(notes, "notes", 1000),
            "created_at": utc_now(),
            "closed_at": None if findings else utc_now(),
        },
    )
    for finding in findings:
        insert_row(
            db,
            "compliance_findings",
            {
                "check_id": check_id,
                "rule": finding.rule,
                "severity": finding.severity,
                "item_id": finding.item_id,
                "expected": finding.expected,
                "observed": finding.observed,
                "detail": finding.detail,
            },
        )
    db.audit(
        actor,
        "compliance.run",
        "compliance_check",
        check_id,
        {"code": code, "result": result, "score_bps": score, "findings": len(findings)},
    )
    return get_compliance_check(db, code)


def get_compliance_check(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE c.code = ?", code, "compliance check", "check code")


def list_compliance_checks(
    db: Database,
    protocol_code: str | None = None,
    result: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CHECK_STATUSES)
    result = v.require_choice(result, CHECK_RESULTS, "result") if result else None
    return list_select(
        db,
        _SELECT,
        "c.checked_at DESC, c.code",
        limit,
        ("p.code", protocol_code),
        ("c.result", result),
        ("c.status", status),
    )


def list_findings(
    db: Database,
    check_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, FINDING_STATUSES)
    severity = v.require_choice(severity, FINDING_SEVERITIES, "severity") if severity else None
    return list_select(
        db,
        "SELECT f.*, c.code AS check_code, i.code AS item_code"
        " FROM compliance_findings f"
        " JOIN compliance_checks c ON c.id = f.check_id"
        " LEFT JOIN items i ON i.id = f.item_id",
        "f.id",
        limit,
        ("c.code", check_code),
        ("f.status", status),
        ("f.severity", severity),
    )


@mutation
def resolve_finding(
    db: Database, actor: str, finding_id: int, decision: str, resolution: str
) -> Row:
    """Resolve or accept one finding; criticals need a second pair of eyes."""
    decision = v.require_choice(decision, ("resolved", "accepted"), "decision")
    if type(finding_id) is not int or finding_id < 1:
        raise ValidationError(f"finding id must be a positive whole number: {finding_id!r}")
    row = db.query_one(
        "SELECT f.*, c.code AS check_code, c.checked_by FROM compliance_findings f"
        " JOIN compliance_checks c ON c.id = f.check_id WHERE f.id = ?",
        (finding_id,),
    )
    if row is None:
        raise NotFoundError(f"no such compliance finding: {finding_id}")
    if row["status"] != "open":
        raise StateError(f"finding {finding_id} is already {row['status']}")
    if row["severity"] == "critical" and actor == row["checked_by"]:
        raise ConflictError("a critical finding cannot be closed by the checker who raised it")
    update_row(
        db,
        "compliance_findings",
        finding_id,
        {
            "status": decision,
            "resolved_by": actor,
            "resolved_at": utc_now(),
            "resolution": v.require_text(resolution, "resolution", 1000),
        },
    )
    remaining = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM compliance_findings WHERE check_id = ? AND status = 'open'",
        (row["check_id"],),
    )
    if remaining == 0:
        update_row(
            db,
            "compliance_checks",
            int(row["check_id"]),
            {"status": "closed", "closed_at": utc_now()},
        )
    db.audit(
        actor,
        "compliance.finding",
        "compliance_check",
        int(row["check_id"]),
        {"finding": finding_id, "decision": decision},
    )
    decided = db.query_one(
        "SELECT f.*, c.code AS check_code FROM compliance_findings f"
        " JOIN compliance_checks c ON c.id = f.check_id WHERE f.id = ?",
        (finding_id,),
    )
    if decided is None:  # pragma: no cover - row was just updated
        raise StateError(f"finding {finding_id} vanished")
    return decided
