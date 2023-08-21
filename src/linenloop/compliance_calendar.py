"""Regulatory compliance calendar: generic obligations and occurrences.

An obligation is described generically -- title, category, owner,
frequency, first due date -- with a free-text source reference the
operator fills in; no jurisdiction-specific rule names are baked in.
Occurrences are generated deterministically from the first due date
by frequency, each covering the period since the previous due date,
and generation is idempotent: re-running it creates only the
occurrences that are missing. Completion, attestation and evidence
live in :mod:`linenloop.compliance_evidence`.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import (
    FREQUENCIES,
    advance,
    as_of_date,
    optional_plant_id,
    optional_staff_id,
)

OBLIGATION_CATEGORIES = (
    "safety",
    "environmental",
    "financial",
    "employment",
    "data",
    "operational",
    "reporting",
    "other",
)
OBLIGATION_STATUSES = ("active", "paused", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
OCCURRENCE_STATUSES = ("pending", "completed", "waived")
_SELECT = (
    "SELECT o.*, s.code AS owner_code, p.code AS plant_code"
    " FROM compliance_obligations o LEFT JOIN staff s ON s.id = o.owner_staff_id"
    " LEFT JOIN plants p ON p.id = o.plant_id"
)
_OCC_SELECT = (
    "SELECT occ.*, o.code AS obligation_code, o.title AS obligation_title,"
    " o.category AS obligation_category, o.evidence_required, o.attestation_required,"
    " o.lead_days, s.code AS owner_code,"
    " (SELECT COUNT(*) FROM compliance_evidence e WHERE e.occurrence_id = occ.id)"
    "   AS evidence_records"
    " FROM compliance_occurrences occ"
    " JOIN compliance_obligations o ON o.id = occ.obligation_id"
    " LEFT JOIN staff s ON s.id = o.owner_staff_id"
)


@mutation
def add_obligation(
    db: Database,
    actor: str,
    code: str,
    title: str,
    category: str,
    frequency: str,
    first_due_on: str,
    owner_code: str | None = None,
    plant_code: str | None = None,
    description: str = "",
    source_reference: str = "",
    lead_days: int = 14,
    evidence_required: bool = True,
    attestation_required: bool = True,
) -> Row:
    code = v.require_code(code, "obligation code")
    v.require_int(lead_days, "lead days", 0, 365)
    ensure_new_code(db, "compliance_obligations", code, "obligation")
    cursor = db.execute(
        "INSERT INTO compliance_obligations (code, title, category, description,"
        " source_reference, owner_staff_id, plant_id, frequency, first_due_on, lead_days,"
        " evidence_required, attestation_required, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(title, "title"),
            v.require_choice(category, OBLIGATION_CATEGORIES, "category"),
            v.optional_text(description, "description", 2000),
            v.optional_text(source_reference, "source reference", 200),
            optional_staff_id(db, owner_code),
            optional_plant_id(db, plant_code),
            v.require_choice(frequency, FREQUENCIES, "frequency"),
            v.parse_date(first_due_on, "first due date").isoformat(),
            lead_days,
            1 if evidence_required else 0,
            1 if attestation_required else 0,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "compliance.obligation_add",
        "compliance_obligation",
        int(cursor.lastrowid or 0),
        {"code": code, "frequency": frequency},
    )
    return get_obligation(db, code)


def get_obligation(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE o.code = ?", code, "obligation", "obligation code")


def list_obligations(
    db: Database,
    status: str | None = None,
    category: str | None = None,
    owner_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, OBLIGATION_STATUSES)
    if category is not None:
        category = v.require_choice(category, OBLIGATION_CATEGORIES, "category")
    where, params = optional_where(
        ("o.status", status), ("o.category", category), ("s.code", owner_code)
    )
    return db.query(f"{_SELECT}{where} ORDER BY o.code LIMIT ?", (*params, limit))


@mutation
def set_obligation_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, OBLIGATION_STATUSES, "status")
    obligation = get_obligation(db, code)
    check_transition(str(obligation["status"]), status, _TRANSITIONS, "obligation", code)
    db.execute(
        "UPDATE compliance_obligations SET status = ? WHERE id = ?", (status, obligation["id"])
    )
    db.audit(
        actor,
        "compliance.obligation_status",
        "compliance_obligation",
        int(obligation["id"]),
        {"code": code, "to": status},
    )
    return get_obligation(db, code)


def due_dates(frequency: str, first_due: date, through: date) -> list[date]:
    """Every due date from ``first_due`` up to and including ``through``."""
    # Anchored to the first due date, so month-end clamping (31 Jan ->
    # 28 Feb) does not drift every later occurrence (28 Mar, 28 Apr...).
    dates: list[date] = []
    steps = 0
    while True:
        current = advance(first_due, frequency, steps)
        if current > through:
            return dates
        dates.append(current)
        if len(dates) > 1000:
            raise ConflictError("occurrence generation would exceed 1000 dates; narrow the range")
        steps += 1


@mutation
def generate_occurrences(db: Database, actor: str, code: str, through_on: str) -> dict[str, object]:
    """Generate missing occurrences for one obligation up to a date.

    Occurrence codes are deterministic (``<obligation>-<due date>``)
    and the (obligation, due date) pair is unique, so re-running
    generation after a pause or a wider horizon never duplicates.
    """
    obligation = get_obligation(db, code)
    if obligation["status"] == "retired":
        raise StateError(f"obligation {code} is retired; occurrences are not generated")
    through = v.parse_date(through_on, "through date")
    first_due = date.fromisoformat(str(obligation["first_due_on"]))
    if through < first_due:
        raise ConflictError("through date precedes the first due date; nothing to generate")
    existing = {
        str(row["due_on"])
        for row in db.query(
            "SELECT due_on FROM compliance_occurrences WHERE obligation_id = ?", (obligation["id"],)
        )
    }
    created: list[str] = []
    previous: date | None = None
    for due in due_dates(str(obligation["frequency"]), first_due, through):
        period_start = (
            previous + timedelta(days=1)
            if previous
            else advance(due, str(obligation["frequency"]), -1) + timedelta(days=1)
        )
        if due.isoformat() not in existing:
            occ_code = f"{code}-{due.isoformat()}"
            v.require_code(occ_code, "occurrence code")
            db.execute(
                "INSERT INTO compliance_occurrences (code, obligation_id, due_on,"
                " period_start_on, period_end_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    occ_code,
                    obligation["id"],
                    due.isoformat(),
                    period_start.isoformat(),
                    due.isoformat(),
                    utc_now(),
                ),
            )
            created.append(occ_code)
        previous = due
    db.audit(
        actor,
        "compliance.generate",
        "compliance_obligation",
        int(obligation["id"]),
        {"code": code, "created": len(created), "through": through.isoformat()},
    )
    return {
        "obligation": code,
        "created": created,
        "created_count": len(created),
        "through": through.isoformat(),
    }


@mutation
def generate_all(db: Database, actor: str, through_on: str) -> dict[str, object]:
    """Generate occurrences for every active obligation (one transaction)."""
    through = v.parse_date(through_on, "through date")
    rows = db.query("SELECT code FROM compliance_obligations WHERE status = 'active' ORDER BY code")
    results = []
    total = 0
    for row in rows:
        obligation = get_obligation(db, str(row["code"]))
        if date.fromisoformat(str(obligation["first_due_on"])) > through:
            continue
        result = generate_occurrences(db, actor, str(row["code"]), through_on)
        results.append(result)
        total += int(str(result["created_count"]))
    return {"through": through.isoformat(), "obligations": results, "created_count": total}


def get_occurrence(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_OCC_SELECT} WHERE occ.code = ?", code, "occurrence", "occurrence code"
    )


def list_occurrences(
    db: Database,
    status: str | None = None,
    obligation_code: str | None = None,
    due_before: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, OCCURRENCE_STATUSES)
    clauses = [
        "(? IS NULL OR occ.status = ?)",
        "(? IS NULL OR o.code = ?)",
        "(? IS NULL OR occ.due_on <= ?)",
    ]
    due = v.parse_date(due_before, "due before").isoformat() if due_before else None
    rows = db.query(
        f"{_OCC_SELECT} WHERE {' AND '.join(clauses)} ORDER BY occ.due_on, occ.code LIMIT ?",
        (status, status, obligation_code, obligation_code, due, due, limit),
    )
    day = date.today()
    for row in rows:
        row["overdue"] = row["status"] == "pending" and str(row["due_on"]) < day.isoformat()
    return rows


def upcoming(db: Database, as_of: str | None = None, within_days: int | None = None) -> list[Row]:
    """Pending occurrences due within each obligation's lead window (or a given one)."""
    day = as_of_date(as_of)
    if within_days is not None:
        v.require_int(within_days, "within days", 0, 3650)
    rows = db.query(f"{_OCC_SELECT} WHERE occ.status = 'pending' ORDER BY occ.due_on, occ.code")
    result: list[Row] = []
    for row in rows:
        due = date.fromisoformat(str(row["due_on"]))
        window = within_days if within_days is not None else int(row["lead_days"])
        if due <= day + timedelta(days=window):
            row["days_until_due"] = (due - day).days
            row["overdue"] = due < day
            result.append(row)
    return result
