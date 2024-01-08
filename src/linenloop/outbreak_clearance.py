"""Outbreak clearance and closure: criteria earned, response priced.

Clearance requires elapsed time, passing checks after containment,
no open critical findings, decided actions and dispositioned
quarantine. Closure prices actions plus destroyed stock."""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.healthcare_common import checked_moment, count_rows, parse_moment_text, update_row
from linenloop.outbreak_response import action_row
from linenloop.outbreaks import get_outbreak
from linenloop.ward_protocols import get_protocol


def _clearance_blockers(db: Database, outbreak: Row, at: str) -> list[str]:
    blockers: list[str] = []
    declared = parse_moment_text(str(outbreak["declared_at"]), "declared at")
    earliest = declared + timedelta(days=int(outbreak["min_clearance_days"]))
    if parse_moment_text(at, "at") < earliest:
        blockers.append(f"minimum clearance time runs to {earliest.isoformat(timespec='minutes')}")
    passes = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM compliance_checks"
        " WHERE outbreak_id = ? AND result = 'pass' AND checked_at > ?",
        (outbreak["id"], outbreak["contained_at"]),
    )
    required = int(outbreak["required_clearance_checks"])
    if passes < required:
        blockers.append(f"{passes}/{required} passing clearance checks after containment")
    open_critical = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM compliance_findings f"
        " JOIN compliance_checks c ON c.id = f.check_id"
        " WHERE c.outbreak_id = ? AND f.status = 'open'"
        " AND f.severity = 'critical'",
        (outbreak["id"],),
    )
    if open_critical:
        blockers.append(f"{open_critical} open critical finding(s)")
    pending = [
        str(row["kind"])
        for row in db.query(
            "SELECT kind FROM outbreak_actions WHERE outbreak_id = ?"
            " AND status = 'pending' AND kind != 'clearance_review'"
            " ORDER BY kind",
            (outbreak["id"],),
        )
    ]
    if pending:
        blockers.append(f"pending actions: {', '.join(pending)}")
    held = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM stock_quarantines"
        " WHERE outbreak_id = ? AND status = 'quarantined'",
        (outbreak["id"],),
    )
    if held:
        blockers.append(f"{held} stock quarantine(s) without a disposition")
    return blockers


@mutation
def clear_outbreak(db: Database, actor: str, code: str, at: str, clearance_note: str) -> Row:
    """Clear a contained outbreak once every criterion is met."""
    outbreak = get_outbreak(db, code)
    if outbreak["status"] != "contained":
        raise StateError(f"outbreak {code} is {outbreak['status']}, not contained")
    blockers = _clearance_blockers(db, outbreak, at)
    if blockers:
        raise ConflictError(f"outbreak {code} cannot clear: {'; '.join(blockers)}")
    review = action_row(db, outbreak, "clearance_review")
    update_row(
        db,
        "outbreak_actions",
        int(review["id"]),
        {
            "status": "done",
            "done_at": checked_moment(at, "at"),
            "done_by": actor,
            "note": v.require_text(clearance_note, "clearance note", 1000),
        },
    )
    update_row(
        db,
        "outbreaks",
        int(outbreak["id"]),
        {
            "status": "cleared",
            "cleared_at": checked_moment(at, "at"),
            "clearance_note": v.require_text(clearance_note, "clearance note", 1000),
            "enhanced_deactivated_at": checked_moment(at, "at"),
        },
    )
    if outbreak["enhanced_protocol_id"]:
        still_used = count_rows(
            db,
            "SELECT COUNT(*) AS n FROM outbreaks"
            " WHERE enhanced_protocol_id = ? AND id != ?"
            " AND status IN ('declared', 'contained')",
            (outbreak["enhanced_protocol_id"], outbreak["id"]),
        )
        protocol = get_protocol(db, str(outbreak["enhanced_protocol_code"]))
        if not still_used and protocol["status"] == "active":
            update_row(db, "ward_protocols", int(protocol["id"]), {"status": "suspended"})
            db.audit(
                actor,
                "protocol.status",
                "ward_protocol",
                int(protocol["id"]),
                {
                    "code": protocol["code"],
                    "from": "active",
                    "to": "suspended",
                    "reason": "outbreak cleared",
                },
            )
    db.audit(actor, "outbreak.clear", "outbreak", int(outbreak["id"]), {"code": code})
    return get_outbreak(db, code)


@mutation
def close_outbreak(db: Database, actor: str, code: str, at: str, summary: str) -> Row:
    """Close a cleared outbreak and price the whole response."""
    outbreak = get_outbreak(db, code)
    if outbreak["status"] != "cleared":
        raise StateError(f"outbreak {code} is {outbreak['status']}, not cleared")
    destroyed = db.query_one(
        "SELECT COALESCE(SUM(total_value_cents), 0) AS total"
        " FROM stock_quarantines WHERE outbreak_id = ?"
        " AND disposition = 'destroyed'",
        (outbreak["id"],),
    )
    response_cost = int(outbreak["action_cost_cents"]) + int(destroyed["total"] if destroyed else 0)
    update_row(
        db,
        "outbreaks",
        int(outbreak["id"]),
        {
            "status": "closed",
            "closed_at": checked_moment(at, "at"),
            "close_summary": v.require_text(summary, "summary", 2000),
            "response_cost_cents": response_cost,
        },
    )
    db.audit(
        actor,
        "outbreak.close",
        "outbreak",
        int(outbreak["id"]),
        {"code": code, "response_cost_cents": response_cost},
    )
    return get_outbreak(db, code)
