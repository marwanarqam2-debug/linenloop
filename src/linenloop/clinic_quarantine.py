"""Infection-flagged returns: quarantine and decontamination.

When an exchange collects flagged pieces -- the blanket off an
infectious transport, the drape from a contaminated surgery -- a
quarantine case opens automatically with a deadline one site SLA
after the exchange moment. The case moves quarantined -> decon ->
cleared, or to destroyed when the pieces cannot be recovered;
clearing and destroying are second-person acts, because whoever
flagged the load is never who releases it back to stock. Turnaround
is whole hours from flag to release, and a release past the
deadline ledgers ``sla_breached`` permanently: a late decon is a
fact about the service, not a status to tidy away.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.clinic_common import moment_after_hours, parse_moment_text, stamp
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import (
    fetch_coded_row,
    insert_audited,
    list_select,
    move_status,
    require_second_person,
)

QUARANTINE_STATUSES = ("quarantined", "decon", "cleared", "destroyed")
_QUARANTINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "quarantined": ("decon", "destroyed"),
    "decon": ("cleared", "destroyed"),
    "cleared": (),
    "destroyed": (),
}
_QUARANTINE_SELECT = (
    "SELECT x.*, e.code AS exchange_code, p.code AS programme_code,"
    " s.code AS site_code"
    " FROM clinic_quarantines x"
    " JOIN clinic_exchanges e ON e.id = x.exchange_id"
    " JOIN clinic_programmes p ON p.id = x.programme_id"
    " JOIN clinic_sites s ON s.id = p.site_id"
)


def create_for_exchange(
    db: Database,
    actor: str,
    exchange: Row,
    programme_id: int,
    flagged_qty: int,
    occurred_at: datetime,
    sla_hours: int,
) -> str:
    """Open the quarantine case an infection-flagged exchange owes.

    Runs inside the exchange mutation's transaction; the case code
    is the exchange code suffixed ``-Q`` so the pair reads together
    on a delivery note. A collision refuses the whole exchange
    rather than merging two flagged loads into one case.
    """
    code = f"{exchange['code']}-Q"
    if db.query_one("SELECT id FROM clinic_quarantines WHERE code = ?", (code,)):
        raise ConflictError(f"quarantine code already exists: {code}")
    insert_audited(
        db,
        actor,
        "clinic_quarantines",
        "clinic_quarantine",
        "clinic_quarantine.create",
        {
            "code": code,
            "exchange_id": exchange["id"],
            "programme_id": programme_id,
            "qty": flagged_qty,
            "flagged_at": v.moment_text(occurred_at),
            "due_at": moment_after_hours(occurred_at, sla_hours),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "exchange": exchange["code"], "qty": flagged_qty},
    )
    return code


def get_quarantine(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _QUARANTINE_SELECT, code, "quarantine case")


def list_quarantines(
    db: Database,
    status: str | None = None,
    site_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, QUARANTINE_STATUSES)
    site = v.require_code(site_code, "site code") if site_code else None
    return list_select(
        db, _QUARANTINE_SELECT, "x.due_at, x.code", limit, ("x.status", cleaned), ("s.code", site)
    )


@mutation
def move_quarantine(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    case = get_quarantine(db, code)
    target = v.require_choice(status, QUARANTINE_STATUSES, "quarantine status")
    if not on.strip():
        raise ConflictError(f"moving a quarantine case to {target} needs the moment (--on)")
    moment, moment_text = parse_moment_text(on, "quarantine moment")
    flagged = v.parse_moment(str(case["flagged_at"]), "flagged moment")
    if moment < flagged:
        raise ConflictError("a quarantine case cannot move before it was flagged")
    extra: dict[str, object] = {}
    if target == "decon":
        extra = {"decon_started_at": moment_text}
    elif target in ("cleared", "destroyed"):
        require_second_person(actor, str(case["created_by"]), f"quarantine {target}")
        if target == "cleared":
            started = v.parse_moment(str(case["decon_started_at"]), "decon start")
            if moment < started:
                raise ConflictError("a quarantine case cannot clear before decon started")
        due = v.parse_moment(str(case["due_at"]), "decon deadline")
        extra = {
            "cleared_by": actor,
            "cleared_at": moment_text,
            "turnaround_hours": int((moment - flagged).total_seconds()) // 3600,
            "sla_breached": 1 if moment > due else 0,
        }
    move_status(
        db,
        actor,
        "clinic_quarantines",
        "clinic_quarantine",
        "quarantine case",
        case,
        target,
        _QUARANTINE_TRANSITIONS,
        extra=extra,
    )
    return get_quarantine(db, code)


def overdue_quarantines(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    """Open cases past their decon deadline, with hours overdue."""
    moment, moment_text = parse_moment_text(as_of, "as of moment")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        f"{_QUARANTINE_SELECT} WHERE x.status IN ('quarantined', 'decon')"
        " AND x.due_at < ? ORDER BY x.due_at, x.code LIMIT ?",
        (moment_text, limit),
    )
    for row in rows:
        due = v.parse_moment(str(row["due_at"]), "decon deadline")
        row["hours_overdue"] = int((moment - due).total_seconds()) // 3600
    return rows


def decon_stats(db: Database, site_code: str | None = None) -> Row:
    """Cleared/destroyed turnaround and breach counts, exactly."""
    site = v.require_code(site_code, "site code") if site_code else None
    row = db.query_one(
        "SELECT COUNT(*) AS closed_cases,"
        " COALESCE(SUM(q.sla_breached), 0) AS breached_cases,"
        " COALESCE(SUM(q.turnaround_hours), 0) AS turnaround_hours_total,"
        " COALESCE(SUM(q.qty), 0) AS flagged_qty"
        " FROM clinic_quarantines q"
        " JOIN clinic_programmes p ON p.id = q.programme_id"
        " JOIN clinic_sites s ON s.id = p.site_id"
        " WHERE q.status IN ('cleared', 'destroyed')"
        "   AND (? IS NULL OR s.code = ?)",
        (site, site),
    )
    stats = dict(row) if row else {}
    closed = int(stats.get("closed_cases", 0))
    total = int(stats.get("turnaround_hours_total", 0))
    stats["site_code"] = site or ""
    stats["average_turnaround_milli_hours"] = (total * 1000) // closed if closed else 0
    return stats
