"""Theatre case scheduling: slots, conflicts and cancellation.

A case books one theatre for duration plus turnover; overlaps are
refused naming the conflicting case. No patient identity is stored
-- ``case_ref`` is the hospital's opaque reference. A critical
outbreak blocks elective cases; cancelling releases packs."""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.healthcare_common import (
    checked_moment,
    insert_row,
    open_outbreak_for,
    parse_moment_text,
    require_count,
    resolve_hospital,
    set_pack_status,
    update_row,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.theatre_procedures import get_procedure

CASE_STATUSES = (
    "scheduled",
    "prepared",
    "in_progress",
    "completed",
    "cancelled",
)
URGENCIES = ("elective", "urgent", "emergency")
CASE_SELECT = (
    "SELECT tc.*, cu.code AS customer_code, s.code AS site_code,"
    " pr.code AS procedure_code, pr.specialty, pr.turnover_minutes,"
    " (SELECT COUNT(*) FROM case_pack_allocations a WHERE a.case_id = tc.id"
    "   AND a.status IN ('reserved', 'issued')) AS allocated_packs,"
    " (SELECT COUNT(*) FROM case_pack_allocations a WHERE a.case_id = tc.id"
    "   AND a.status IN ('opened', 'wasted')) AS opened_packs"
    " FROM theatre_cases tc"
    " JOIN customers cu ON cu.id = tc.customer_id"
    " JOIN customer_sites s ON s.id = tc.site_id"
    " JOIN procedure_types pr ON pr.id = tc.procedure_id"
)


def get_case(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{CASE_SELECT} WHERE tc.code = ?", code, "theatre case", "case code")


def list_cases(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    procedure_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CASE_STATUSES)
    return list_select(
        db,
        CASE_SELECT,
        "tc.scheduled_at, tc.code",
        limit,
        ("cu.code", customer_code),
        ("tc.status", status),
        ("pr.code", procedure_code),
    )


def list_case_allocations(db: Database, case_code: str) -> list[Row]:
    case = get_case(db, case_code)
    return db.query(
        "SELECT a.*, p.code AS pack_code, p.status AS pack_status,"
        " p.expires_on, t.code AS pack_type_code"
        " FROM case_pack_allocations a"
        " JOIN sterile_packs p ON p.id = a.pack_id"
        " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
        " WHERE a.case_id = ? ORDER BY t.code, p.code",
        (case["id"],),
    )


def _slot_conflict(
    db: Database,
    customer_id: int,
    site_id: int,
    theatre_label: str,
    scheduled_at: str,
    occupied_minutes: int,
    exclude_case_id: int | None,
) -> Row | None:
    start = parse_moment_text(scheduled_at, "scheduled at")
    end = start + timedelta(minutes=occupied_minutes)
    rows = db.query(
        "SELECT tc.*, pr.turnover_minutes FROM theatre_cases tc"
        " JOIN procedure_types pr ON pr.id = tc.procedure_id"
        " WHERE tc.customer_id = ? AND tc.site_id = ? AND tc.theatre_label = ?"
        " AND tc.status IN ('scheduled', 'prepared', 'in_progress')"
        " AND (? IS NULL OR tc.id != ?)",
        (customer_id, site_id, theatre_label, exclude_case_id, exclude_case_id),
    )
    for row in rows:
        other_start = parse_moment_text(str(row["scheduled_at"]), "scheduled at")
        other_end = other_start + timedelta(
            minutes=int(row["estimated_minutes"]) + int(row["turnover_minutes"])
        )
        if start < other_end and other_start < end:
            return row
    return None


def _check_outbreak_gate(db: Database, customer_id: int, site_id: int, urgency: str) -> None:
    outbreak = open_outbreak_for(db, customer_id, site_id)
    if outbreak and outbreak["severity"] == "critical" and urgency == "elective":
        raise StateError(
            f"outbreak {outbreak['code']} is critical at this site;"
            " elective cases are not scheduled into it"
        )


@mutation
def schedule_case(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    procedure_code: str,
    scheduled_at: str,
    theatre_label: str,
    case_ref: str,
    urgency: str = "elective",
    estimated_minutes: int | None = None,
) -> Row:
    """Book a case; the estimate defaults to the procedure duration."""
    code = v.require_code(code, "case code")
    urgency = v.require_choice(urgency, URGENCIES, "urgency")
    procedure = get_procedure(db, procedure_code)
    if procedure["status"] != "active":
        raise StateError(f"procedure {procedure_code} is {procedure['status']}")
    customer, site = resolve_hospital(db, customer_code, site_code)
    if site is None:  # resolve_hospital returns a site when named
        raise ValidationError("a theatre case needs a site")
    estimate = (
        int(procedure["duration_minutes"])
        if estimated_minutes is None
        else require_count(estimated_minutes, "estimated minutes", 5, 1440)
    )
    theatre = v.require_text(theatre_label, "theatre", 100)
    when = checked_moment(scheduled_at, "scheduled at")
    _check_outbreak_gate(db, int(customer["id"]), int(site["id"]), urgency)
    conflict = _slot_conflict(
        db,
        int(customer["id"]),
        int(site["id"]),
        theatre,
        when,
        estimate + int(procedure["turnover_minutes"]),
        None,
    )
    if conflict:
        raise ConflictError(
            f"theatre {theatre} is booked by case {conflict['code']} at {conflict['scheduled_at']}"
        )
    ensure_new_code(db, "theatre_cases", code, "theatre case")
    case_id = insert_row(
        db,
        "theatre_cases",
        {
            "code": code,
            "customer_id": int(customer["id"]),
            "site_id": int(site["id"]),
            "procedure_id": int(procedure["id"]),
            "scheduled_at": when,
            "theatre_label": theatre,
            "case_ref": v.require_text(case_ref, "case reference", 100),
            "urgency": urgency,
            "estimated_minutes": estimate,
            "created_by": actor,
            "created_at": utc_now(),
        },
    )
    db.audit(
        actor, "case.schedule", "theatre_case", case_id, {"code": code, "procedure": procedure_code}
    )
    return get_case(db, code)


@mutation
def reschedule_case(db: Database, actor: str, code: str, scheduled_at: str, reason: str) -> Row:
    """Move a case; allocated packs must still be sterile on the day."""
    case = get_case(db, code)
    if case["status"] not in ("scheduled", "prepared"):
        raise StateError(f"case {code} is {case['status']}; it cannot move")
    when = checked_moment(scheduled_at, "scheduled at")
    _check_outbreak_gate(db, int(case["customer_id"]), int(case["site_id"]), str(case["urgency"]))
    conflict = _slot_conflict(
        db,
        int(case["customer_id"]),
        int(case["site_id"]),
        str(case["theatre_label"]),
        when,
        int(case["estimated_minutes"]) + int(case["turnover_minutes"]),
        int(case["id"]),
    )
    if conflict:
        raise ConflictError(
            f"theatre {case['theatre_label']} is booked by case"
            f" {conflict['code']} at {conflict['scheduled_at']}"
        )
    new_day = parse_moment_text(when, "scheduled at").date()
    for allocation in list_case_allocations(db, code):
        expires = allocation["expires_on"]
        if (
            allocation["status"] in ("reserved", "issued")
            and expires
            and v.parse_date(str(expires), "expires on") < new_day
        ):
            raise ConflictError(
                f"pack {allocation['pack_code']} expires {expires},"
                " before the new slot; release it before rescheduling"
            )
    update_row(db, "theatre_cases", int(case["id"]), {"scheduled_at": when})
    db.audit(
        actor,
        "case.reschedule",
        "theatre_case",
        int(case["id"]),
        {
            "code": code,
            "from": case["scheduled_at"],
            "to": when,
            "reason": v.require_text(reason, "reason", 500),
        },
    )
    return get_case(db, code)


@mutation
def cancel_case(db: Database, actor: str, code: str, reason: str, at: str) -> Row:
    """Cancel a booked case and release its reserved packs."""
    case = get_case(db, code)
    if case["status"] not in ("scheduled", "prepared"):
        raise StateError(f"case {code} is {case['status']}; it cannot be cancelled")
    for allocation in list_case_allocations(db, code):
        if allocation["status"] not in ("reserved", "issued"):
            continue
        pack = db.query_one("SELECT * FROM sterile_packs WHERE id = ?", (allocation["pack_id"],))
        if pack is not None:
            set_pack_status(
                db,
                actor,
                pack,
                "case_cancelled",
                "sterile",
                at,
                extra={"holder_customer_id": None, "holder_site_id": None, "issued_at": None},
                reference=code,
            )
        db.execute(
            "UPDATE case_pack_allocations SET status = 'released', closed_at = ?"
            " WHERE case_id = ? AND pack_id = ?",
            (checked_moment(at, "at"), case["id"], allocation["pack_id"]),
        )
    update_row(
        db,
        "theatre_cases",
        int(case["id"]),
        {
            "status": "cancelled",
            "cancel_reason": v.require_text(reason, "reason", 500),
        },
    )
    db.audit(actor, "case.cancel", "theatre_case", int(case["id"]), {"code": code})
    return get_case(db, code)
