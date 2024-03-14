"""Returns intake closure and yield reporting.

An intake closes only when every disposition has completed --
graded pieces that were routed but never arrived at wash, repair
or disposal are still the centre's problem. Cancellation is for
intakes that never got graded, with a reason. The yield report
values graded pieces at grade recovery shares of replacement cost
(integer cents, floored per line), sets handling charges against
that recovery, and lists open intakes older than a stated age as
the backlog a manager must clear. An overdue backlog is a
negative answer.
"""

from __future__ import annotations

from typing import Any

from linenloop import returns_centres, returns_grading, returns_intakes
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError

ACTIONS = ("close", "cancel")


@mutation
def advance_intake(
    db: Database, actor: str, code: str, action: str, at: str, reason: str = ""
) -> Row:
    action = v.require_choice(action, ACTIONS, "action")
    intake = returns_intakes.get_intake(db, code)
    moment = sc.parse_moment(at, "at")
    if action == "close":
        if intake["status"] != "dispositioned":
            raise StateError(f"intake {code} is {intake['status']}; closing needs dispositioned")
        open_rows = db.query_one(
            "SELECT COUNT(*) AS n FROM returns_dispositions WHERE intake_id = ?"
            " AND status != 'completed'",
            (intake["id"],),
        )
        if open_rows is not None and int(open_rows["n"]) > 0:
            raise ConflictError(f"intake {code} has {open_rows['n']} incomplete disposition(s)")
        db.execute(
            "UPDATE returns_intakes SET status = 'closed', closed_at = ? WHERE id = ?",
            (sc.format_moment(moment), intake["id"]),
        )
    else:
        if intake["status"] not in ("received", "counted"):
            raise StateError(f"intake {code} is {intake['status']}; only ungraded intakes cancel")
        cleaned = v.require_text(reason, "reason")
        db.execute(
            "UPDATE returns_intakes SET status = 'cancelled', reason = ? WHERE id = ?",
            (cleaned, intake["id"]),
        )
    db.audit(
        actor,
        f"returns_intake.{action}",
        "returns_intake",
        int(intake["id"]),
        {"code": code, "at": sc.format_moment(moment)},
    )
    return returns_intakes.get_intake(db, code)


def yield_report(
    db: Database,
    period_start: str,
    period_end: str,
    as_of: str,
    max_age_days: int,
    centre_code: str | None = None,
) -> dict[str, Any]:
    start, end = v.parse_period(period_start, period_end)
    moment = sc.parse_moment(as_of, "as of")
    max_age = sc.require_quantity(max_age_days, "max age days", 0, 3650)
    if centre_code is not None:
        returns_centres.get_centre(db, centre_code)
    graded = db.query(
        "SELECT g.grade, g.disposition, g.quantity, i.replacement_cents"
        " FROM returns_grade_counts g"
        " JOIN returns_lines l ON l.id = g.line_id"
        " JOIN returns_intakes n ON n.id = l.intake_id"
        " JOIN returns_centres c ON c.id = n.centre_id"
        " JOIN items i ON i.id = l.item_id"
        " WHERE substr(n.received_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR c.code = ?) AND n.status != 'cancelled'",
        (start.isoformat(), end.isoformat(), centre_code, centre_code),
    )
    by_grade: dict[str, dict[str, int]] = {
        grade: {"pieces": 0, "recovery_cents": 0} for grade in returns_grading.GRADES
    }
    for row in graded:
        bucket = by_grade[str(row["grade"])]
        bucket["pieces"] += int(row["quantity"])
        bucket["recovery_cents"] += (
            int(row["quantity"])
            * int(row["replacement_cents"])
            * returns_grading.GRADE_RECOVERY_BPS[str(row["grade"])]
            // 10000
        )
    total_pieces = sum(bucket["pieces"] for bucket in by_grade.values())
    handling = db.query_one(
        "SELECT COALESCE(SUM(d.handling_cents), 0) AS n FROM returns_dispositions d"
        " JOIN returns_intakes n ON n.id = d.intake_id"
        " JOIN returns_centres c ON c.id = n.centre_id"
        " WHERE substr(n.received_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR c.code = ?)",
        (start.isoformat(), end.isoformat(), centre_code, centre_code),
    )
    handling_cents = int(handling["n"]) if handling else 0
    recovery_cents = sum(bucket["recovery_cents"] for bucket in by_grade.values())
    open_rows = db.query(
        "SELECT n.code, n.status, n.received_at, n.declared_pieces,"
        " c.code AS centre_code FROM returns_intakes n"
        " JOIN returns_centres c ON c.id = n.centre_id"
        " WHERE n.status NOT IN ('closed', 'cancelled')"
        " AND (? IS NULL OR c.code = ?) ORDER BY n.received_at, n.code",
        (centre_code, centre_code),
    )
    backlog: list[Row] = []
    for row in open_rows:
        received = sc.parse_moment(str(row["received_at"]), "received at")
        age_days = sc.minutes_between(received, moment) // (60 * 24)
        if age_days > max_age:
            backlog.append({**row, "age_days": age_days})
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "centre_code": centre_code,
        "pieces_graded": total_pieces,
        "grades": [
            {
                "grade": grade,
                "disposition": returns_grading.GRADE_DISPOSITION[grade],
                "pieces": by_grade[grade]["pieces"],
                "share_bps": sc.bps(by_grade[grade]["pieces"], total_pieces),
                "recovery_cents": by_grade[grade]["recovery_cents"],
            }
            for grade in returns_grading.GRADES
        ],
        "recovery_cents": recovery_cents,
        "handling_cents": handling_cents,
        "net_cents": recovery_cents - handling_cents,
        "backlog": backlog,
    }
