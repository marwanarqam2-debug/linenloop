"""Recognition entries: moving deferred revenue into revenue.

An entry recognises one schedule line whose period has ended. Each
entry carries the deferred balance before and after it, so the chain
reconciles line by line: deferred-after of one entry is
deferred-before of the next, and the final entry lands on exactly
zero. Reversing an entry reopens its line and restores the deferred
balance; the reversed entry stays on record, because revenue that
was recognised and then un-recognised is a fact an auditor asks
about, not a row to delete.
"""

from __future__ import annotations

from typing import Any

from linenloop import periods
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import fetch_by_code, list_select
from linenloop.revenue import get_schedule

_SELECT = (
    "SELECT re.*, rs.code AS schedule_code, rl.period_start, rl.period_end"
    " FROM revenue_recognition_entries re"
    " JOIN revenue_schedules rs ON rs.id = re.schedule_id"
    " JOIN revenue_schedule_lines rl ON rl.id = re.line_id"
)


def get_entry(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE re.code = ?", code, "recognition entry")


def list_entries(db: Database, schedule_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(db, _SELECT, "re.id", limit, ("rs.code", schedule_code))


@mutation
def recognize_due(db: Database, actor: str, schedule_code: str, as_of: str) -> Row:
    """Recognise every pending line whose period ended by ``as_of``.

    Lines are recognised in period order and only whole: a period
    still running recognises nothing yet, rather than a pro-rated
    guess that next month would have to un-guess. Recognising into a
    closed accounting period is refused by the period lock.
    """
    day = v.parse_date(as_of, "as-of date")
    schedule = get_schedule(db, schedule_code)
    if schedule["status"] != "active":
        raise StateError(f"revenue schedule {schedule_code} is {schedule['status']}, not active")
    periods.require_open_for_date(db, day.isoformat(), "recognise revenue")
    due = [
        line
        for line in schedule["lines"]
        if line["status"] == "pending" and str(line["period_end"]) <= day.isoformat()
    ]
    deferred = int(schedule["deferred_cents"])
    created: list[Row] = []
    for line in due:
        amount = int(line["amount_cents"])
        code = f"{schedule_code}-{str(line['period_start'])[:7]}"
        existing = db.query_one(
            "SELECT id, status FROM revenue_recognition_entries WHERE code = ?", (code,)
        )
        if existing and existing["status"] == "posted":
            raise ConflictError(f"recognition entry {code} already posted")
        if existing:
            # A reversed entry keeps its code; the re-recognition is a
            # new entry naming the same period, suffixed, not a rewrite.
            suffix = 2
            while db.query_one(
                "SELECT id FROM revenue_recognition_entries WHERE code = ?",
                (f"{code}-{suffix}",),
            ):
                suffix += 1
            code = f"{code}-{suffix}"
        cursor = db.execute(
            "INSERT INTO revenue_recognition_entries (code, schedule_id, line_id,"
            " amount_cents, recognized_on, deferred_before_cents,"
            " deferred_after_cents, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                schedule["id"],
                line["id"],
                amount,
                day.isoformat(),
                deferred,
                deferred - amount,
                actor,
                utc_now(),
            ),
        )
        db.execute(
            "UPDATE revenue_schedule_lines SET status = 'recognized' WHERE id = ?",
            (line["id"],),
        )
        db.audit(
            actor,
            "revenue.recognize",
            "revenue_recognition_entry",
            int(cursor.lastrowid or 0),
            {
                "schedule": schedule_code,
                "amount_cents": amount,
                "period": line["period_start"],
            },
        )
        deferred -= amount
        created.append(get_entry(db, code))
    remaining = db.query_one(
        "SELECT COUNT(*) AS n FROM revenue_schedule_lines"
        " WHERE schedule_id = ? AND status = 'pending'",
        (schedule["id"],),
    )
    if remaining and int(remaining["n"]) == 0:
        if deferred != 0:
            raise StateError(
                f"revenue schedule {schedule_code} would complete with"
                f" {deferred} cents still deferred"
            )
        db.execute(
            "UPDATE revenue_schedules SET status = 'completed' WHERE id = ?",
            (schedule["id"],),
        )
    result = get_schedule(db, schedule_code)
    result["entries_created"] = created
    result["recognized_now_cents"] = sum(int(entry["amount_cents"]) for entry in created)
    return result


@mutation
def reverse_entry(db: Database, actor: str, code: str, reason: str) -> Row:
    """Reverse one posted entry, reopening its schedule line.

    Only the latest posted entry of a schedule may reverse: the
    deferred chain is ordered, and pulling a middle link out would
    leave every later before/after pair describing a balance that
    never existed. Reverse backwards, one stated step at a time.
    """
    v.require_text(reason, "reason")
    entry = get_entry(db, code)
    if entry["status"] != "posted":
        raise StateError(f"recognition entry {code} is {entry['status']}, not posted")
    latest = db.query_one(
        "SELECT code FROM revenue_recognition_entries"
        " WHERE schedule_id = ? AND status = 'posted' ORDER BY id DESC LIMIT 1",
        (entry["schedule_id"],),
    )
    if latest is None or str(latest["code"]) != code:
        raise ConflictError(
            f"recognition entry {code} is not the latest posted entry; reverse in reverse order"
        )
    schedule = get_schedule(db, str(entry["schedule_code"]))
    if schedule["status"] not in ("active", "completed"):
        raise StateError(f"revenue schedule {entry['schedule_code']} is {schedule['status']}")
    db.execute(
        "UPDATE revenue_recognition_entries SET status = 'reversed', reversal_reason = ?"
        " WHERE id = ?",
        (reason, entry["id"]),
    )
    db.execute(
        "UPDATE revenue_schedule_lines SET status = 'pending' WHERE id = ?",
        (entry["line_id"],),
    )
    if schedule["status"] == "completed":
        db.execute(
            "UPDATE revenue_schedules SET status = 'active' WHERE id = ?",
            (schedule["id"],),
        )
    db.audit(
        actor,
        "revenue.reverse",
        "revenue_recognition_entry",
        int(entry["id"]),
        {"code": code, "reason": reason},
    )
    return get_entry(db, code)


def deferred_report(db: Database, as_of: str) -> dict[str, Any]:
    """Deferred and recognised totals that reconcile to schedule totals.

    ``recognized + deferred = total`` is checked, not assumed: a
    schedule whose entries do not reconcile is named in the report
    and the caller exits 1, because a deferred-revenue figure that
    does not add up is worse than no figure.
    """
    day = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT rs.code, rs.status, rs.total_cents, cu.code AS customer_code,"
        " COALESCE((SELECT SUM(amount_cents) FROM revenue_recognition_entries re"
        "   WHERE re.schedule_id = rs.id AND re.status = 'posted'"
        "   AND re.recognized_on <= ?), 0) AS recognized_cents,"
        " COALESCE((SELECT SUM(amount_cents) FROM revenue_schedule_lines rl"
        "   WHERE rl.schedule_id = rs.id AND rl.status <> 'cancelled'), 0)"
        "   AS lines_cents"
        " FROM revenue_schedules rs LEFT JOIN customers cu ON cu.id = rs.customer_id"
        " WHERE rs.status IN ('active', 'completed') ORDER BY rs.code",
        (day.isoformat(),),
    )
    lines: list[dict[str, Any]] = []
    unreconciled: list[str] = []
    for row in rows:
        total = int(row["total_cents"])
        recognized = int(row["recognized_cents"])
        deferred = total - recognized
        reconciles = int(row["lines_cents"]) == total and 0 <= recognized <= total
        if not reconciles:
            unreconciled.append(str(row["code"]))
        lines.append(
            {
                "schedule_code": row["code"],
                "customer_code": row["customer_code"],
                "status": row["status"],
                "total_cents": total,
                "recognized_cents": recognized,
                "deferred_cents": deferred,
                "reconciles": reconciles,
            }
        )
    return {
        "as_of": day.isoformat(),
        "schedules": lines,
        "total_cents": sum(line["total_cents"] for line in lines),
        "recognized_cents": sum(line["recognized_cents"] for line in lines),
        "deferred_cents": sum(line["deferred_cents"] for line in lines),
        "unreconciled": unreconciled,
    }


def recognition_in_period(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Revenue recognised in a period, by schedule, exact to the cent."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT rs.code AS schedule_code, COUNT(*) AS entries,"
        " COALESCE(SUM(re.amount_cents), 0) AS amount_cents"
        " FROM revenue_recognition_entries re"
        " JOIN revenue_schedules rs ON rs.id = re.schedule_id"
        " WHERE re.status = 'posted' AND re.recognized_on BETWEEN ? AND ?"
        " GROUP BY rs.code ORDER BY rs.code",
        (start.isoformat(), end.isoformat()),
    )
    if not rows:
        # An empty period is an answer, stated as one.
        return {
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "schedules": [],
            "total_cents": 0,
        }
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "schedules": rows,
        "total_cents": sum(int(row["amount_cents"]) for row in rows),
    }
