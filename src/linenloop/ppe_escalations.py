"""Non-compliance escalation: turning a compliance gap into owned work.

The sweep reads compliance for a customer (or one site) and opens
an escalation per problem kind, with a severity and a due date the
operator states via a grace period. It is idempotent: an already
open escalation for the same wearer, category and reason is
reported as existing, never duplicated -- enforced by a partial
unique index as well as this check. Escalations close only with a
stated resolution, or are waived with a stated reason; neither
happens by silence.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.ppe_categories import get_category
from linenloop.ppe_compliance import PROBLEM_KINDS, site_compliance
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)
from linenloop.uniforms import get_wearer

SEVERITIES = ("low", "medium", "high", "critical")
ESCALATION_STATUSES = ("open", "acknowledged", "resolved", "waived")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("acknowledged", "resolved", "waived"),
    "acknowledged": ("resolved", "waived"),
    "resolved": (),
    "waived": (),
}
# Expired or missing protection is the wearer unprotected today;
# an overdue inspection or fit test is protection of unknown state.
_SEVERITY = {
    "missing": "high",
    "expired": "critical",
    "inspection_overdue": "medium",
    "fit_test": "medium",
}

_SELECT = (
    "SELECT e.*, wr.code AS wearer_code, cat.code AS category_code,"
    " r.code AS requirement_code, st.code AS assigned_staff_code"
    " FROM ppe_escalations e"
    " JOIN wearers wr ON wr.id = e.wearer_id"
    " JOIN ppe_categories cat ON cat.id = e.category_id"
    " LEFT JOIN ppe_requirements r ON r.id = e.requirement_id"
    " LEFT JOIN staff st ON st.id = e.assigned_staff_id"
)


def _next_code(db: Database, prefix: str) -> str:
    """Next derived escalation code, e.g. ``ESC-0007``."""
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM ppe_escalations WHERE code LIKE ?",
        (prefix + "-%",),
    )
    number = int(row["n"]) + 1 if row else 1
    while db.query_one(
        "SELECT id FROM ppe_escalations WHERE code = ?", (f"{prefix}-{number:04d}",)
    ):
        number += 1
    return f"{prefix}-{number:04d}"


@mutation
def open_escalation(
    db: Database,
    actor: str,
    code: str,
    wearer_code: str,
    category_code: str,
    reason_kind: str,
    opened_on: str,
    due_on: str,
    severity: str | None = None,
    assigned_staff_code: str | None = None,
) -> Row:
    """Open one escalation by hand (the sweep is the usual path)."""
    code = v.require_code(code)
    ensure_new_code(db, "ppe_escalations", code, "PPE escalation")
    wearer = w.active_wearer(db, wearer_code)
    category = get_category(db, category_code)
    reason_kind = v.require_choice(reason_kind, PROBLEM_KINDS, "reason kind")
    opened = w.parse_day(opened_on, "opened date")
    due = w.parse_day(due_on, "due date")
    w.check_date_order(opened, due, "opened date", "due date")
    chosen = (
        v.require_choice(severity, SEVERITIES, "severity")
        if severity is not None
        else _SEVERITY[reason_kind]
    )
    assigned = w.optional_staff(db, assigned_staff_code, "assigned staff")
    clash = db.query_one(
        "SELECT code FROM ppe_escalations WHERE wearer_id = ?"
        " AND category_id = ? AND reason_kind = ?"
        " AND status IN ('open', 'acknowledged')",
        (wearer["id"], category["id"], reason_kind),
    )
    if clash is not None:
        raise StateError(
            f"escalation {clash['code']} is already open for this wearer, category and reason"
        )
    cursor = db.execute(
        "INSERT INTO ppe_escalations (code, wearer_id, category_id,"
        " reason_kind, severity, opened_on, due_on, assigned_staff_id,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            wearer["id"],
            category["id"],
            reason_kind,
            chosen,
            opened.isoformat(),
            due.isoformat(),
            assigned["id"] if assigned else None,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "ppe_escalation.open",
        "ppe_escalation",
        int(cursor.lastrowid or 0),
        {"code": code, "wearer": wearer_code, "reason": reason_kind},
    )
    return get_escalation(db, code)


def get_escalation(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _SELECT + " WHERE e.code = ?", code, "PPE escalation", "escalation code"
    )


@mutation
def escalate_non_compliance(
    db: Database,
    actor: str,
    customer_code: str,
    as_of: str,
    grace_days: int,
    site_code: str | None = None,
    assigned_staff_code: str | None = None,
) -> Row:
    """Sweep compliance and open escalations for every problem found.

    ``grace_days`` is required: how long a gap may stand before it
    is overdue is policy the operator states, not a default. The
    result separates created from already-open so a re-run reads
    as "nothing new", not as fresh failure.
    """
    day = w.parse_day(as_of, "as of")
    grace = w.require_count(grace_days, "grace days", 0, 365)
    assigned = w.optional_staff(db, assigned_staff_code, "assigned staff")
    report = site_compliance(db, customer_code, day.isoformat(), site_code)
    created: list[str] = []
    existing: list[str] = []
    for wearer_row in report["rows"]:
        wearer = get_wearer(db, str(wearer_row["wearer_code"]))
        for line in wearer_row["requirements"]:
            category = get_category(db, str(line["category_code"]))
            requirement = db.query_one(
                "SELECT id FROM ppe_requirements WHERE code = ?",
                (line["requirement_code"],),
            )
            for problem in line["problems"]:
                clash = db.query_one(
                    "SELECT code FROM ppe_escalations WHERE wearer_id = ?"
                    " AND category_id = ? AND reason_kind = ?"
                    " AND status IN ('open', 'acknowledged')",
                    (wearer["id"], category["id"], problem),
                )
                if clash is not None:
                    existing.append(str(clash["code"]))
                    continue
                code = _next_code(db, "ESC")
                cursor = db.execute(
                    "INSERT INTO ppe_escalations (code, wearer_id, category_id,"
                    " requirement_id, reason_kind, severity, opened_on, due_on,"
                    " assigned_staff_id, created_by, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        code,
                        wearer["id"],
                        category["id"],
                        requirement["id"] if requirement else None,
                        problem,
                        _SEVERITY[problem],
                        day.isoformat(),
                        w.day_plus(day, grace),
                        assigned["id"] if assigned else None,
                        actor,
                        utc_now(),
                    ),
                )
                db.audit(
                    actor,
                    "ppe_escalation.open",
                    "ppe_escalation",
                    int(cursor.lastrowid or 0),
                    {
                        "code": code,
                        "wearer": wearer_row["wearer_code"],
                        "reason": problem,
                        "sweep": True,
                    },
                )
                created.append(code)
    return {
        "customer_code": customer_code,
        "site_code": site_code,
        "as_of": day.isoformat(),
        "wearers": report["wearers"],
        "non_compliant_wearers": report["non_compliant_wearers"],
        "created": created,
        "already_open": existing,
        "open_total": len(created) + len(existing),
    }


def list_escalations(
    db: Database,
    status: str | None = None,
    wearer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, ESCALATION_STATUSES)
    if wearer_code is not None:
        get_wearer(db, wearer_code)
    return list_select(db, _SELECT, "e.code", limit, ("e.status", status), ("wr.code", wearer_code))


def overdue_escalations(db: Database, as_of: str) -> list[Row]:
    """Open escalations past due, most overdue first."""
    day = w.parse_day(as_of, "as of")
    rows = db.query(
        _SELECT + " WHERE e.status IN ('open', 'acknowledged') AND e.due_on < ?"
        " ORDER BY e.due_on, e.code",
        (day.isoformat(),),
    )
    for row in rows:
        row["days_overdue"] = (day - w.parse_day(str(row["due_on"]), "due")).days
    return rows


@mutation
def decide_escalation(
    db: Database,
    actor: str,
    code: str,
    status: str,
    resolution: str = "",
    resolved_on: str | None = None,
) -> Row:
    """Acknowledge, resolve or waive an escalation.

    Resolving and waiving both require a stated resolution/reason
    and a date; acknowledging records who took ownership. A waived
    escalation is a decision on record, not a deleted problem.
    """
    status = v.require_choice(status, ESCALATION_STATUSES, "status")
    escalation = get_escalation(db, code)
    check_transition(str(escalation["status"]), status, _TRANSITIONS, "PPE escalation", code)
    if status == "acknowledged":
        db.execute(
            "UPDATE ppe_escalations SET status = 'acknowledged', acknowledged_by = ? WHERE id = ?",
            (actor, escalation["id"]),
        )
    else:
        text = w.require_reason(resolution, "resolution")
        if resolved_on is None:
            raise StateError("resolving or waiving needs a stated date")
        resolved = w.parse_day(resolved_on, "resolved date")
        w.check_date_order(
            w.parse_day(str(escalation["opened_on"]), "opened date"),
            resolved,
            "opened date",
            "resolved date",
        )
        db.execute(
            "UPDATE ppe_escalations SET status = ?, resolution = ?, resolved_on = ? WHERE id = ?",
            (status, text, resolved.isoformat(), escalation["id"]),
        )
    db.audit(
        actor,
        "ppe_escalation.decide",
        "ppe_escalation",
        int(escalation["id"]),
        {"code": code, "from": escalation["status"], "to": status},
    )
    return get_escalation(db, code)
