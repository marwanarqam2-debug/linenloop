"""Payroll export preparation: gross pay per period, before tax.

This module prepares what a payroll provider needs -- paid minutes,
contract minutes, overtime minutes and premium, night/weekend
allowances, gross cents -- and deliberately stops there. Tax,
pension and statutory deductions belong to the provider and the
jurisdiction; computing them here would be a confident wrong answer.
Lines are persisted at preparation time from confirmed/completed
roster shifts, so finalising freezes the figures even if rates or
rosters later change. Exports are deterministic text or CSV whose
SHA-256 is stored, so a re-export can be proved identical.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
)
from linenloop.rostering import ShiftInterval, overtime_minutes
from linenloop.workforce_common import (
    contract_minutes,
    cover_cost_cents,
    require_premium_bps,
)

RUN_STATUSES = ("draft", "finalised", "exported", "cancelled")
EXPORT_FORMATS = ("csv", "text")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("finalised", "cancelled"),
    "finalised": ("exported", "cancelled"),
    "exported": (),
    "cancelled": (),
}
_SELECT = "SELECT * FROM payroll_runs WHERE code = ?"
_COLUMNS = (
    "staff_code",
    "name",
    "role",
    "shifts",
    "paid_minutes",
    "contract_minutes",
    "overtime_minutes",
    "hourly_rate_cents",
    "night_shifts",
    "weekend_shifts",
    "base_cents",
    "premium_cents",
    "allowance_cents",
    "gross_cents",
)


def _compute_lines(
    db: Database, start: str, end: str, premium_bps: int, night_cents: int, weekend_cents: int
) -> list[Row]:
    """Per-person gross figures from roster shifts in the period.

    A shift belongs to the period by its start date, night means it
    touches 23:00-05:00 (the rostering definition), weekend means it
    starts on Saturday or Sunday. Only people with paid shifts get a
    line; a zero line would tell the provider nothing.
    """
    period_start, period_end = v.parse_period(start, end)
    rows = db.query(
        "SELECT s.id AS staff_id, s.code AS staff_code, s.name, s.role,"
        " s.weekly_contract_minutes, s.hourly_rate_cents, r.starts_at, r.ends_at,"
        " r.break_minutes FROM roster_shifts r JOIN staff s ON s.id = r.staff_id"
        " WHERE r.status IN ('confirmed', 'completed')"
        " AND substr(r.starts_at, 1, 10) BETWEEN ? AND ? ORDER BY s.code, r.starts_at",
        (start, end),
    )
    buckets: dict[str, Row] = {}
    for row in rows:
        interval = ShiftInterval(
            "",
            datetime.fromisoformat(str(row["starts_at"])),
            datetime.fromisoformat(str(row["ends_at"])),
            int(row["break_minutes"]),
        )
        bucket = buckets.setdefault(
            str(row["staff_code"]),
            {
                "staff_id": int(row["staff_id"]),
                "staff_code": row["staff_code"],
                "name": row["name"],
                "role": row["role"],
                "shifts": 0,
                "paid_minutes": 0,
                "contract_minutes": contract_minutes(
                    int(row["weekly_contract_minutes"]), period_start, period_end
                ),
                "hourly_rate_cents": int(row["hourly_rate_cents"]),
                "night_shifts": 0,
                "weekend_shifts": 0,
            },
        )
        bucket["shifts"] = int(bucket["shifts"]) + 1
        bucket["paid_minutes"] = int(bucket["paid_minutes"]) + interval.paid_minutes
        bucket["night_shifts"] = int(bucket["night_shifts"]) + (1 if interval.is_night else 0)
        weekend = interval.starts_at.weekday() >= 5
        bucket["weekend_shifts"] = int(bucket["weekend_shifts"]) + (1 if weekend else 0)
    lines: list[Row] = []
    for bucket in buckets.values():
        overtime = overtime_minutes(int(bucket["paid_minutes"]), int(bucket["contract_minutes"]))
        base, premium, _ = cover_cost_cents(
            int(bucket["paid_minutes"]), overtime, int(bucket["hourly_rate_cents"]), premium_bps
        )
        allowance = int(bucket["night_shifts"]) * night_cents
        allowance += int(bucket["weekend_shifts"]) * weekend_cents
        lines.append(
            {
                **bucket,
                "overtime_minutes": overtime,
                "base_cents": base,
                "premium_cents": premium,
                "allowance_cents": allowance,
                "gross_cents": base + premium + allowance,
            }
        )
    return lines


def preview_payroll(
    db: Database,
    period_start: str,
    period_end: str,
    premium_bps: int = 5000,
    night_allowance_cents: int = 0,
    weekend_allowance_cents: int = 0,
) -> Row:
    """The lines a run would persist, with totals, writing nothing."""
    require_premium_bps(premium_bps)
    v.require_int(night_allowance_cents, "night allowance cents", 0, 1000000)
    v.require_int(weekend_allowance_cents, "weekend allowance cents", 0, 1000000)
    lines = _compute_lines(
        db, period_start, period_end, premium_bps, night_allowance_cents, weekend_allowance_cents
    )
    return {
        "period_start": period_start,
        "period_end": period_end,
        "premium_bps": premium_bps,
        "lines": lines,
        **_totals(lines),
    }


def _totals(lines: list[Row]) -> Row:
    return {
        "staff_count": len(lines),
        "paid_minutes": sum(int(line["paid_minutes"]) for line in lines),
        "overtime_minutes": sum(int(line["overtime_minutes"]) for line in lines),
        "base_cents": sum(int(line["base_cents"]) for line in lines),
        "premium_cents": sum(int(line["premium_cents"]) for line in lines),
        "allowance_cents": sum(int(line["allowance_cents"]) for line in lines),
        "gross_cents": sum(int(line["gross_cents"]) for line in lines),
    }


@mutation
def prepare_run(
    db: Database,
    actor: str,
    code: str,
    period_start: str,
    period_end: str,
    premium_bps: int = 5000,
    night_allowance_cents: int = 0,
    weekend_allowance_cents: int = 0,
) -> Row:
    """Persist a draft run and its lines from the current roster."""
    code = v.require_code(code, "payroll run code")
    preview = preview_payroll(
        db, period_start, period_end, premium_bps, night_allowance_cents, weekend_allowance_cents
    )
    # Two live runs over one period would double-pay on export; a
    # cancelled run frees the period, a draft must be cancelled first.
    clash = db.query_one(
        "SELECT code FROM payroll_runs WHERE status != 'cancelled'"
        " AND period_start <= ? AND period_end >= ? ORDER BY code LIMIT 1",
        (period_end, period_start),
    )
    if clash:
        raise StateError(f"payroll run {clash['code']} already covers part of this period")
    if not preview["lines"]:
        raise ValidationError(f"no confirmed or completed shifts in {period_start} to {period_end}")
    ensure_new_code(db, "payroll_runs", code, "payroll run")
    cursor = db.execute(
        "INSERT INTO payroll_runs (code, period_start, period_end, premium_bps,"
        " night_allowance_cents, weekend_allowance_cents, staff_count, paid_minutes,"
        " overtime_minutes, base_cents, premium_cents, allowance_cents, gross_cents,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            period_start,
            period_end,
            premium_bps,
            night_allowance_cents,
            weekend_allowance_cents,
            preview["staff_count"],
            preview["paid_minutes"],
            preview["overtime_minutes"],
            preview["base_cents"],
            preview["premium_cents"],
            preview["allowance_cents"],
            preview["gross_cents"],
            actor,
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for line in preview["lines"]:
        db.execute(
            "INSERT INTO payroll_lines (run_id, staff_id, shifts, paid_minutes,"
            " contract_minutes, overtime_minutes, hourly_rate_cents, night_shifts,"
            " weekend_shifts, base_cents, premium_cents, allowance_cents, gross_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                line["staff_id"],
                line["shifts"],
                line["paid_minutes"],
                line["contract_minutes"],
                line["overtime_minutes"],
                line["hourly_rate_cents"],
                line["night_shifts"],
                line["weekend_shifts"],
                line["base_cents"],
                line["premium_cents"],
                line["allowance_cents"],
                line["gross_cents"],
            ),
        )
    db.audit(
        actor,
        "workforce.payroll_prepare",
        "payroll_run",
        run_id,
        {"code": code, "gross_cents": preview["gross_cents"]},
    )
    return get_run(db, code)


def get_run(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT, code, "payroll run", "payroll run code")


def list_runs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, RUN_STATUSES)
    return list_coded(db, "payroll_runs", limit, ("status", status))


def list_lines(db: Database, code: str) -> list[Row]:
    run = get_run(db, code)
    return db.query(
        "SELECT l.*, s.code AS staff_code, s.name, s.role FROM payroll_lines l"
        " JOIN staff s ON s.id = l.staff_id WHERE l.run_id = ? ORDER BY s.code",
        (run["id"],),
    )


@mutation
def set_run_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Finalise a draft or cancel a draft/finalised run.

    Exported is reached only through export, so the stored hash
    always describes a file that was actually generated.
    """
    status = v.require_choice(status, RUN_STATUSES, "status")
    if status == "exported":
        raise ValidationError("exporting is the export command, not a status move")
    if status == "draft":
        raise ValidationError("a payroll run cannot move back to draft")
    run = get_run(db, code)
    check_transition(str(run["status"]), status, _TRANSITIONS, "payroll run", code)
    db.execute(
        "UPDATE payroll_runs SET status = ?,"
        " finalised_at = CASE WHEN ? = 'finalised' THEN ? ELSE finalised_at END"
        " WHERE id = ?",
        (status, status, utc_now(), run["id"]),
    )
    db.audit(
        actor,
        "workforce.payroll_status",
        "payroll_run",
        int(run["id"]),
        {"code": code, "to": status},
    )
    return get_run(db, code)


def render_export(run: Row, lines: list[Row], export_format: str) -> str:
    """Deterministic export body: sorted lines, totals, no timestamps.

    Timestamps would make every re-export differ and the stored hash
    useless as proof two files are the same payment instruction.
    """
    v.require_choice(export_format, EXPORT_FORMATS, "export format")
    totals = _totals(lines)
    if export_format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(["linenloop-payroll", run["code"], run["period_start"], run["period_end"]])
        writer.writerow(_COLUMNS)
        for line in lines:
            writer.writerow([line[column] for column in _COLUMNS])
        writer.writerow(
            [
                "TOTAL",
                "",
                "",
                sum(int(line["shifts"]) for line in lines),
                totals["paid_minutes"],
                "",
                totals["overtime_minutes"],
                "",
                "",
                "",
                totals["base_cents"],
                totals["premium_cents"],
                totals["allowance_cents"],
                totals["gross_cents"],
            ]
        )
        return buffer.getvalue()
    rows = [
        f"linenloop payroll {run['code']} {run['period_start']} to {run['period_end']}",
        " ".join(_COLUMNS),
    ]
    rows.extend(" ".join(str(line[column]) for column in _COLUMNS) for line in lines)
    rows.append(
        f"TOTAL staff={totals['staff_count']} paid_minutes={totals['paid_minutes']}"
        f" overtime_minutes={totals['overtime_minutes']}"
        f" gross_cents={totals['gross_cents']}"
    )
    return "\n".join(rows) + "\n"


def export_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


@mutation
def export_run(db: Database, actor: str, code: str, export_format: str = "csv") -> Row:
    """Generate the export file body and record its hash.

    Only a finalised run exports; re-exporting an exported run in the
    same format returns the identical body and hash, while a
    different format re-renders and updates the recorded hash.
    """
    export_format = v.require_choice(export_format, EXPORT_FORMATS, "export format")
    run = get_run(db, code)
    if run["status"] not in ("finalised", "exported"):
        raise StateError(f"payroll run {code} is {run['status']}; finalise it before export")
    body = render_export(run, list_lines(db, code), export_format)
    digest = export_hash(body)
    db.execute(
        "UPDATE payroll_runs SET status = 'exported', export_format = ?,"
        " export_hash = ?, exported_at = ? WHERE id = ?",
        (export_format, digest, utc_now(), run["id"]),
    )
    db.audit(
        actor,
        "workforce.payroll_export",
        "payroll_run",
        int(run["id"]),
        {"code": code, "format": export_format, "hash": digest},
    )
    return {**get_run(db, code), "export_body": body}


def verify_export(db: Database, code: str) -> Row:
    """Re-render the recorded format and compare against the hash."""
    run = get_run(db, code)
    if not run["export_hash"]:
        raise StateError(f"payroll run {code} has not been exported")
    body = render_export(run, list_lines(db, code), str(run["export_format"]))
    digest = export_hash(body)
    return {
        "run_code": code,
        "format": run["export_format"],
        "stored_hash": run["export_hash"],
        "computed_hash": digest,
        "matches": 1 if digest == run["export_hash"] else 0,
        "gross_cents": int(run["gross_cents"]),
    }


def payroll_summary(db: Database, period_start: str, period_end: str) -> Row:
    """Live (non-cancelled) run totals overlapping a period."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS runs, COALESCE(SUM(staff_count), 0) AS staff,"
        " COALESCE(SUM(paid_minutes), 0) AS paid, COALESCE(SUM(overtime_minutes), 0) AS overtime,"
        " COALESCE(SUM(premium_cents), 0) AS premium,"
        " COALESCE(SUM(allowance_cents), 0) AS allowance,"
        " COALESCE(SUM(gross_cents), 0) AS gross FROM payroll_runs"
        " WHERE status != 'cancelled' AND period_start <= ? AND period_end >= ?",
        (end.isoformat(), start.isoformat()),
    )
    row = row or {}
    return {
        "period_start": period_start,
        "period_end": period_end,
        "runs": int(row.get("runs", 0)),
        "staff_count": int(row.get("staff", 0)),
        "paid_minutes": int(row.get("paid", 0)),
        "overtime_minutes": int(row.get("overtime", 0)),
        "premium_cents": int(row.get("premium", 0)),
        "allowance_cents": int(row.get("allowance", 0)),
        "gross_cents": int(row.get("gross", 0)),
    }


def compare_runs(db: Database, code_a: str, code_b: str) -> list[Row]:
    """Per-person gross movement between two runs, joiners included.

    A person in only one run appears with zero on the other side:
    payroll variance explained by joiners and leavers is exactly
    what a finance reviewer asks about first.
    """
    lines_a = {str(line["staff_code"]): line for line in list_lines(db, code_a)}
    lines_b = {str(line["staff_code"]): line for line in list_lines(db, code_b)}
    rows: list[Row] = []
    for staff_code in sorted(set(lines_a) | set(lines_b)):
        a, b = lines_a.get(staff_code), lines_b.get(staff_code)
        gross_a = int(a["gross_cents"]) if a else 0
        gross_b = int(b["gross_cents"]) if b else 0
        rows.append(
            {
                "staff_code": staff_code,
                "name": (b or a or {}).get("name", ""),
                "paid_minutes_a": int(a["paid_minutes"]) if a else 0,
                "paid_minutes_b": int(b["paid_minutes"]) if b else 0,
                "overtime_minutes_a": int(a["overtime_minutes"]) if a else 0,
                "overtime_minutes_b": int(b["overtime_minutes"]) if b else 0,
                "gross_cents_a": gross_a,
                "gross_cents_b": gross_b,
                "gross_delta_cents": gross_b - gross_a,
                "presence": "both" if a and b else ("only_a" if a else "only_b"),
            }
        )
    return sorted(rows, key=lambda r: (-abs(int(r["gross_delta_cents"])), str(r["staff_code"])))
