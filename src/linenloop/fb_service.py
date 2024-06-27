"""Daily table service: covers actually served vs the programme par.

One row per programme per service date. Recording a day snapshots
the expected table pieces from the programme's table lines at the
actual cover count, so a later covers restatement cannot rewrite
yesterday's variance. Closing a day requires the issued pieces to
be accounted for -- returned soiled, returned clean-unused, or
named missing (which feeds loss tracking; it is never silently
absorbed into "returned").
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.fb_programmes import programme_lines
from linenloop.foodbev_common import ceil_div, fetch_programme, ratio_bps, require_count
from linenloop.records import ensure_new_code, fetch_by_code, list_select

_SELECT = (
    "SELECT d.*, p.code AS programme_code, cu.code AS customer_code,"
    " s.code AS site_code FROM fb_service_days d"
    " JOIN fb_programmes p ON p.id = d.programme_id"
    " JOIN customers cu ON cu.id = p.customer_id"
    " JOIN customer_sites s ON s.id = p.site_id"
)


def _expected_table_pieces(db: Database, programme_id: int, covers: int) -> int:
    total = 0
    for line in programme_lines(db, programme_id):
        if line["role"] == "table":
            total += ceil_div(covers * int(line["pieces_per_cover_milli"]), 1000)
    return total


def _decorate(row: Row) -> Row:
    expected = int(row["expected_table_pieces"])
    issued = int(row["sets_issued"])
    row["issue_variance_pieces"] = issued - expected
    row["issue_variance_bps"] = ratio_bps(issued - expected, expected) if expected else None
    accounted = (
        int(row["returned_soiled"]) + int(row["returned_clean"]) + int(row["missing_pieces"])
    )
    row["unaccounted_pieces"] = issued - accounted
    row["covers_variance"] = int(row["covers_actual"]) - int(row["covers_expected"])
    return row


@mutation
def record_service_day(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    service_on: str,
    covers_actual: int,
    sets_issued: int,
) -> Row:
    """Open a service day on an active programme, on a service weekday."""
    code = v.require_code(code)
    day = v.parse_date(service_on, "service date")
    covers = require_count(covers_actual, "covers actual", 0, 100000)
    issued = require_count(sets_issued, "sets issued", 0, 1000000)
    programme = fetch_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"programme {programme_code} is {programme['status']}, not active")
    weekdays = v.parse_weekdays(str(programme["service_weekdays"]), "service weekdays")
    if day.weekday() not in weekdays:
        raise ValidationError(
            f"{day} is not a service weekday for {programme_code} ({programme['service_weekdays']})"
        )
    if day < v.parse_date(str(programme["starts_on"]), "start date"):
        raise ValidationError(f"service date {day} is before the programme starts")
    if programme["ends_on"] and day > v.parse_date(str(programme["ends_on"]), "end date"):
        raise ValidationError(f"service date {day} is after the programme ends")
    duplicate = db.query_one(
        "SELECT code FROM fb_service_days WHERE programme_id = ? AND service_on = ?",
        (programme["id"], day.isoformat()),
    )
    if duplicate:
        raise ConflictError(
            f"programme {programme_code} already has service day {duplicate['code']} on {day}"
        )
    ensure_new_code(db, "fb_service_days", code, "service day")
    expected = _expected_table_pieces(db, int(programme["id"]), covers)
    cursor = db.execute(
        "INSERT INTO fb_service_days (code, programme_id, service_on, covers_expected,"
        " covers_actual, expected_table_pieces, sets_issued, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            programme["id"],
            day.isoformat(),
            int(programme["covers_per_day"]),
            covers,
            expected,
            issued,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "fb_service_day.record",
        "fb_service_day",
        int(cursor.lastrowid or 0),
        {"code": code, "programme": programme_code, "covers_actual": covers},
    )
    return get_service_day(db, code)


def get_service_day(db: Database, code: str) -> Row:
    return _decorate(fetch_by_code(db, _SELECT + " WHERE d.code = ?", code, "service day"))


@mutation
def close_service_day(
    db: Database,
    actor: str,
    code: str,
    returned_soiled: int,
    returned_clean: int,
    missing_pieces: int,
) -> Row:
    """Close a day only when every issued piece is accounted for."""
    soiled = require_count(returned_soiled, "returned soiled", 0, 1000000)
    clean = require_count(returned_clean, "returned clean", 0, 1000000)
    missing = require_count(missing_pieces, "missing pieces", 0, 1000000)
    row = fetch_by_code(db, _SELECT + " WHERE d.code = ?", code, "service day")
    if row["status"] != "open":
        raise StateError(f"service day {code} is {row['status']}")
    accounted = soiled + clean + missing
    if accounted != int(row["sets_issued"]):
        raise ConflictError(
            f"service day {code} issued {row['sets_issued']} pieces but"
            f" {accounted} are accounted for; the difference is not a rounding error"
        )
    db.execute(
        "UPDATE fb_service_days SET returned_soiled = ?, returned_clean = ?,"
        " missing_pieces = ?, status = 'closed' WHERE id = ?",
        (soiled, clean, missing, row["id"]),
    )
    db.audit(
        actor,
        "fb_service_day.close",
        "fb_service_day",
        int(row["id"]),
        {"code": code, "missing_pieces": missing},
    )
    return get_service_day(db, code)


def list_service_days(
    db: Database,
    programme_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    checked = v.check_listing(limit, status, ("open", "closed")) if status else None
    v.require_int(limit, "limit", 1, 10000)
    programme_id: int | None = None
    if programme_code:
        programme_id = int(fetch_programme(db, programme_code)["id"])
    rows = list_select(
        db,
        _SELECT,
        "d.service_on, d.code",
        limit,
        ("d.programme_id", programme_id),
        ("d.status", checked),
    )
    return [_decorate(row) for row in rows]


def service_summary(db: Database, programme_code: str, period_start: str, period_end: str) -> Row:
    """Covers, issue variance and missing rate over a bounded period."""
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 366:
        raise ValidationError("period spans more than a year; split the report")
    programme = fetch_programme(db, programme_code)
    row = db.query_one(
        "SELECT COUNT(*) AS days, COALESCE(SUM(covers_expected), 0) AS covers_expected,"
        " COALESCE(SUM(covers_actual), 0) AS covers_actual,"
        " COALESCE(SUM(expected_table_pieces), 0) AS expected_pieces,"
        " COALESCE(SUM(sets_issued), 0) AS issued,"
        " COALESCE(SUM(missing_pieces), 0) AS missing,"
        " COALESCE(SUM(status = 'open'), 0) AS open_days"
        " FROM fb_service_days WHERE programme_id = ? AND service_on BETWEEN ? AND ?",
        (programme["id"], start.isoformat(), end.isoformat()),
    )
    row = row or {}
    row["programme_code"] = programme_code
    row["period_start"] = start.isoformat()
    row["period_end"] = end.isoformat()
    row["issue_variance_pieces"] = int(row["issued"]) - int(row["expected_pieces"])
    row["missing_bps"] = (
        ratio_bps(int(row["missing"]), int(row["issued"])) if int(row["issued"]) else None
    )
    row["covers_variance_bps"] = (
        ratio_bps(
            int(row["covers_actual"]) - int(row["covers_expected"]), int(row["covers_expected"])
        )
        if int(row["covers_expected"])
        else None
    )
    return row
