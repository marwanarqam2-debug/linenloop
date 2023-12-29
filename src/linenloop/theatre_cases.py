"""Theatre case execution: starting, opening and consumption.

Starting issues reserved packs, opening records consumption pack
by pack, and completing settles unopened packs and prices what
was opened and wasted in exact integer cents."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.case_allocation import require_coverage
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.healthcare_common import (
    checked_moment,
    date_of,
    parse_moment_text,
    set_pack_status,
    update_row,
)
from linenloop.sterile_packs import get_pack
from linenloop.theatre_scheduling import get_case, list_case_allocations


@mutation
def start_case(db: Database, actor: str, code: str, started_at: str) -> Row:
    """Start a prepared (or fully allocated scheduled) case; packs issue."""
    case = get_case(db, code)
    if case["status"] not in ("scheduled", "prepared"):
        raise StateError(f"case {code} is {case['status']}")
    require_coverage(db, case)
    for allocation in list_case_allocations(db, code):
        if allocation["status"] != "reserved":
            continue
        pack = db.query_one("SELECT * FROM sterile_packs WHERE id = ?", (allocation["pack_id"],))
        if pack is not None:
            set_pack_status(
                db,
                actor,
                pack,
                "case_issued",
                "issued",
                started_at,
                extra={"issued_at": checked_moment(started_at, "started at")},
                reference=code,
            )
        db.execute(
            "UPDATE case_pack_allocations SET status = 'issued' WHERE case_id = ? AND pack_id = ?",
            (case["id"], allocation["pack_id"]),
        )
    update_row(
        db,
        "theatre_cases",
        int(case["id"]),
        {
            "status": "in_progress",
            "started_at": checked_moment(started_at, "started at"),
        },
    )
    db.audit(actor, "case.start", "theatre_case", int(case["id"]), {"code": code})
    return get_case(db, code)


@mutation
def open_case_pack(db: Database, actor: str, case_code: str, pack_code: str, opened_at: str) -> Row:
    case = get_case(db, case_code)
    if case["status"] != "in_progress":
        raise StateError(f"case {case_code} is {case['status']}, not in progress")
    pack = get_pack(db, pack_code)
    allocation = db.query_one(
        "SELECT * FROM case_pack_allocations WHERE case_id = ? AND pack_id = ?",
        (case["id"], pack["id"]),
    )
    if allocation is None or allocation["status"] not in ("reserved", "issued"):
        raise NotFoundError(f"pack {pack_code} is not allocated to case {case_code}")
    if pack["expires_on"] and date_of(opened_at, "opened at") > v.parse_date(
        str(pack["expires_on"]), "expires on"
    ):
        raise StateError(f"pack {pack_code} expired on {pack['expires_on']}")
    set_pack_status(
        db,
        actor,
        pack,
        "case_opened",
        "opened",
        opened_at,
        extra={"opened_at": checked_moment(opened_at, "opened at")},
        reference=case_code,
    )
    db.execute(
        "UPDATE case_pack_allocations SET status = 'opened', opened_at = ?"
        " WHERE case_id = ? AND pack_id = ?",
        (checked_moment(opened_at, "opened at"), case["id"], pack["id"]),
    )
    db.audit(
        actor,
        "case.open_pack",
        "theatre_case",
        int(case["id"]),
        {"code": case_code, "pack": pack_code},
    )
    return get_case(db, case_code)


@mutation
def complete_case(
    db: Database,
    actor: str,
    code: str,
    completed_at: str,
    unopened_disposition: str = "sterile",
    wasted_pack_codes: list[str] | None = None,
) -> Row:
    """Complete a case, settle unopened packs and price consumption."""
    disposition = v.require_choice(
        unopened_disposition,
        ("sterile", "soiled", "quarantine"),
        "unopened disposition",
    )
    case = get_case(db, code)
    if case["status"] != "in_progress":
        raise StateError(f"case {code} is {case['status']}, not in progress")
    wasted = wasted_pack_codes or []
    if len(set(wasted)) != len(wasted):
        raise ValidationError("wasted pack codes must not repeat")
    allocations = list_case_allocations(db, code)
    opened_codes = {str(row["pack_code"]) for row in allocations if row["status"] == "opened"}
    unknown_waste = [pack for pack in wasted if pack not in opened_codes]
    if unknown_waste:
        raise ConflictError(
            f"wasted packs were not opened on case {code}: {', '.join(unknown_waste)}"
        )
    started = parse_moment_text(str(case["started_at"]), "started at")
    completed = parse_moment_text(completed_at, "completed at")
    if completed <= started:
        raise ValidationError("completed at must be after started at")
    consumed = 0
    waste = 0
    target = {"sterile": "sterile", "soiled": "returned_soiled", "quarantine": "quarantined"}[
        disposition
    ]
    for allocation in allocations:
        pack = db.query_one("SELECT * FROM sterile_packs WHERE id = ?", (allocation["pack_id"],))
        if pack is None:
            continue
        if allocation["status"] == "opened":
            consumed += int(allocation["pack_value_cents"])
            status = "opened"
            if allocation["pack_code"] in wasted:
                status = "wasted"
                waste += int(allocation["pack_value_cents"])
            db.execute(
                "UPDATE case_pack_allocations SET status = ?, closed_at = ?"
                " WHERE case_id = ? AND pack_id = ?",
                (
                    status,
                    checked_moment(completed_at, "completed at"),
                    case["id"],
                    allocation["pack_id"],
                ),
            )
        elif allocation["status"] in ("reserved", "issued"):
            expired = bool(pack["expires_on"]) and date_of(
                completed_at, "completed at"
            ) > v.parse_date(str(pack["expires_on"]), "expires on")
            settled = "expired" if expired and target == "sterile" else target
            set_pack_status(
                db,
                actor,
                pack,
                "case_returned",
                settled,
                completed_at,
                extra={
                    "holder_customer_id": None,
                    "holder_site_id": None,
                    "issued_at": None,
                    "quarantine_reason": (f"case {code}" if settled == "quarantined" else ""),
                },
                reference=code,
            )
            db.execute(
                "UPDATE case_pack_allocations SET status = 'returned',"
                " closed_at = ? WHERE case_id = ? AND pack_id = ?",
                (checked_moment(completed_at, "completed at"), case["id"], allocation["pack_id"]),
            )
    update_row(
        db,
        "theatre_cases",
        int(case["id"]),
        {
            "status": "completed",
            "completed_at": checked_moment(completed_at, "completed at"),
            "actual_minutes": int((completed - started).total_seconds() // 60),
            "consumed_cents": consumed,
            "waste_cents": waste,
        },
    )
    db.audit(
        actor,
        "case.complete",
        "theatre_case",
        int(case["id"]),
        {"code": code, "consumed_cents": consumed, "waste_cents": waste},
    )
    return get_case(db, code)


def case_consumption(
    db: Database,
    period_start: str,
    period_end: str,
    customer_code: str | None = None,
) -> Row:
    """Completed-case consumption and waste for a period, exact cents."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS cases,"
        " COALESCE(SUM(tc.consumed_cents), 0) AS consumed_cents,"
        " COALESCE(SUM(tc.waste_cents), 0) AS waste_cents,"
        " COALESCE(SUM(tc.actual_minutes), 0) AS actual_minutes,"
        " COALESCE(SUM(tc.estimated_minutes), 0) AS estimated_minutes"
        " FROM theatre_cases tc JOIN customers cu ON cu.id = tc.customer_id"
        " WHERE tc.status = 'completed'"
        " AND substr(tc.completed_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR cu.code = ?)",
        (start.isoformat(), end.isoformat(), customer_code, customer_code),
    )
    cases = int(row["cases"]) if row else 0
    consumed = int(row["consumed_cents"]) if row else 0
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "customer_code": customer_code or "-",
        "cases": cases,
        "consumed_cents": consumed,
        "waste_cents": int(row["waste_cents"]) if row else 0,
        "average_consumed_cents": consumed // cases if cases else None,
        "actual_minutes": int(row["actual_minutes"]) if row else 0,
        "estimated_minutes": int(row["estimated_minutes"]) if row else 0,
    }
