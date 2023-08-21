"""Compliance evidence metadata, completion, attestation, overdue report.

Evidence is metadata only -- filename, SHA-256 hash, size, media type
and a storage reference -- never file content, so the database stays
small and the hash pins exactly which artefact was relied on. An
occurrence that requires evidence cannot complete without at least
one evidence record, and one that requires attestation cannot
complete without a named attester; waiving is explicit and reasoned,
never a silent delete.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.compliance_calendar import get_occurrence
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import ageing_bucket, as_of_date, linked_id, require_sha256

_SELECT = (
    "SELECT e.*, occ.code AS occurrence_code, o.code AS obligation_code,"
    " d.code AS generated_document_code FROM compliance_evidence e"
    " JOIN compliance_occurrences occ ON occ.id = e.occurrence_id"
    " JOIN compliance_obligations o ON o.id = occ.obligation_id"
    " LEFT JOIN generated_documents d ON d.id = e.generated_document_id"
)


@mutation
def add_evidence(
    db: Database,
    actor: str,
    code: str,
    occurrence_code: str,
    filename: str,
    sha256: str,
    size_bytes: int,
    captured_on: str,
    media_type: str = "",
    storage_reference: str = "",
    generated_document_code: str | None = None,
    description: str = "",
) -> Row:
    code = v.require_code(code, "evidence code")
    occurrence = get_occurrence(db, occurrence_code)
    if occurrence["status"] == "waived":
        raise StateError(f"occurrence {occurrence_code} was waived; evidence is not accepted")
    filename = v.require_text(filename, "filename", 255)
    if "/" in filename or "\\" in filename:
        raise ConflictError("filename must be a bare file name, not a path")
    v.require_int(size_bytes, "size bytes", 1, 100000000000)
    ensure_new_code(db, "compliance_evidence", code, "evidence record")
    cursor = db.execute(
        "INSERT INTO compliance_evidence (code, occurrence_id, filename, sha256, size_bytes,"
        " media_type, storage_reference, generated_document_id, captured_on, recorded_by,"
        " description, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            occurrence["id"],
            filename,
            require_sha256(sha256),
            size_bytes,
            v.optional_text(media_type, "media type", 120),
            v.optional_text(storage_reference, "storage reference", 500),
            linked_id(db, "generated_documents", generated_document_code, "generated document"),
            v.parse_date(captured_on, "captured date").isoformat(),
            actor,
            v.optional_text(description, "description", 1000),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "compliance.evidence_add",
        "compliance_evidence",
        int(cursor.lastrowid or 0),
        {"code": code, "occurrence": occurrence_code},
    )
    return get_evidence(db, code)


def get_evidence(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE e.code = ?", code, "evidence record", "evidence code"
    )


def list_evidence(db: Database, occurrence_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    where, params = optional_where(("occ.code", occurrence_code))
    return db.query(f"{_SELECT}{where} ORDER BY e.captured_on, e.code LIMIT ?", (*params, limit))


@mutation
def complete_occurrence(
    db: Database,
    actor: str,
    code: str,
    completed_on: str,
    attestation: str = "",
) -> Row:
    """Complete an occurrence, enforcing its evidence/attestation rules."""
    occurrence = get_occurrence(db, code)
    if occurrence["status"] != "pending":
        raise StateError(f"occurrence {code} is {occurrence['status']}; it cannot complete")
    if int(occurrence["evidence_required"]) and int(occurrence["evidence_records"]) == 0:
        raise ConflictError(f"occurrence {code} requires evidence; record evidence metadata first")
    attestation = v.optional_text(attestation, "attestation", 2000)
    if int(occurrence["attestation_required"]) and not attestation:
        raise ConflictError(f"occurrence {code} requires an attestation statement")
    completed = v.parse_date(completed_on, "completed date")
    db.execute(
        "UPDATE compliance_occurrences SET status = 'completed', completed_on = ?,"
        " completed_by = ?, attestation = ?, attested_by = ?, attested_on = ? WHERE id = ?",
        (
            completed.isoformat(),
            actor,
            attestation,
            actor if attestation else "",
            completed.isoformat() if attestation else None,
            occurrence["id"],
        ),
    )
    db.audit(
        actor,
        "compliance.complete",
        "compliance_occurrence",
        int(occurrence["id"]),
        {"code": code, "late": completed.isoformat() > str(occurrence["due_on"])},
    )
    return get_occurrence(db, code)


@mutation
def waive_occurrence(db: Database, actor: str, code: str, reason: str) -> Row:
    occurrence = get_occurrence(db, code)
    if occurrence["status"] != "pending":
        raise StateError(f"occurrence {code} is {occurrence['status']}; it cannot be waived")
    db.execute(
        "UPDATE compliance_occurrences SET status = 'waived', waived_reason = ?,"
        " waived_by = ? WHERE id = ?",
        (v.require_text(reason, "waiver reason", 1000), actor, occurrence["id"]),
    )
    db.audit(
        actor, "compliance.waive", "compliance_occurrence", int(occurrence["id"]), {"code": code}
    )
    return get_occurrence(db, code)


def overdue_report(db: Database, as_of: str | None = None) -> list[Row]:
    """Pending occurrences past due, most overdue first, with ageing."""
    day = as_of_date(as_of)
    rows = db.query(
        "SELECT occ.code, occ.due_on, o.code AS obligation_code, o.title, o.category,"
        " s.code AS owner_code,"
        " (SELECT COUNT(*) FROM compliance_evidence e WHERE e.occurrence_id = occ.id)"
        "   AS evidence_records"
        " FROM compliance_occurrences occ"
        " JOIN compliance_obligations o ON o.id = occ.obligation_id"
        " LEFT JOIN staff s ON s.id = o.owner_staff_id"
        " WHERE occ.status = 'pending' AND occ.due_on < ?"
        " ORDER BY occ.due_on, occ.code",
        (day.isoformat(),),
    )
    for row in rows:
        days = (day - date.fromisoformat(str(row["due_on"]))).days
        row["days_overdue"] = days
        row["ageing_bucket"] = ageing_bucket(days)
        row["escalation_level"] = 3 if days > 30 else 2 if days > 7 else 1
    return rows


def completion_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Per-obligation occurrence outcomes for due dates in the period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT o.code AS obligation_code, o.category, COUNT(*) AS occurrences,"
        " SUM(CASE WHEN occ.status = 'completed' THEN 1 ELSE 0 END) AS completed,"
        " SUM(CASE WHEN occ.status = 'completed' AND occ.completed_on > occ.due_on"
        "   THEN 1 ELSE 0 END) AS completed_late,"
        " SUM(CASE WHEN occ.status = 'waived' THEN 1 ELSE 0 END) AS waived,"
        " SUM(CASE WHEN occ.status = 'pending' THEN 1 ELSE 0 END) AS pending"
        " FROM compliance_occurrences occ"
        " JOIN compliance_obligations o ON o.id = occ.obligation_id"
        " WHERE occ.due_on BETWEEN ? AND ?"
        " GROUP BY o.code, o.category ORDER BY o.code",
        (start.isoformat(), end.isoformat()),
    )
    from linenloop.risk_common import percent

    for row in rows:
        decided = int(row["completed"]) + int(row["waived"])
        row["on_time_percent"] = percent(
            int(row["completed"]) - int(row["completed_late"]), decided
        )
    return rows
