"""KPI dashboard: operational, financial, quality and people measures.

One period, one honest set of numbers, each defined by the query that
produces it. Snapshots freeze a period's dashboard so month-on-month
comparison compares like with like even after records are corrected.
Rates with no denominator report ``None`` -- a dashboard that invents
0% or 100% from no data teaches people to ignore it.
"""

from __future__ import annotations

import json

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.records import ensure_new_code, fetch_by_code, sum_query


def _rate(numerator: float, denominator: float) -> float | None:
    return round(100 * numerator / denominator, 2) if denominator else None


def operational(db: Database, start: str, end: str) -> Row:
    deliveries = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM deliveries WHERE scheduled_on BETWEEN ? AND ?",
        (start, end),
    )
    delivered = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM deliveries WHERE scheduled_on BETWEEN ? AND ?"
        " AND status = 'delivered'",
        (start, end),
    )
    pieces = sum_query(
        db,
        "SELECT SUM(dl.quantity_actual) AS total FROM delivery_lines dl"
        " JOIN deliveries d ON d.id = dl.delivery_id WHERE dl.kind = 'deliver'"
        " AND d.scheduled_on BETWEEN ? AND ?",
        (start, end),
    )
    batches = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM wash_batches"
        " WHERE substr(finished_at, 1, 10) BETWEEN ? AND ? AND status = 'done'",
        (start, end),
    )
    failed = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM wash_batches"
        " WHERE substr(finished_at, 1, 10) BETWEEN ? AND ? AND status = 'failed'",
        (start, end),
    )
    kg = sum_query(
        db,
        "SELECT SUM(wl.quantity * i.weight_grams) AS total FROM wash_lines wl"
        " JOIN wash_batches b ON b.id = wl.batch_id JOIN items i ON i.id = wl.item_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ? AND b.status = 'done'",
        (start, end),
    )
    return {
        "deliveries_scheduled": deliveries,
        "deliveries_completed": delivered,
        "delivery_completion_percent": _rate(delivered, deliveries),
        "pieces_delivered": pieces,
        "batches_done": batches,
        "batches_failed": failed,
        "batch_failure_percent": _rate(failed, batches + failed),
        "kilograms_washed": round(kg / 1000, 1),
    }


def financial(db: Database, start: str, end: str) -> Row:
    invoiced = sum_query(
        db,
        "SELECT SUM(total_cents) AS total FROM invoices WHERE issued_on BETWEEN ? AND ?"
        " AND status != 'void'",
        (start, end),
    )
    collected = sum_query(
        db,
        "SELECT SUM(amount_cents) AS total FROM payments WHERE paid_on BETWEEN ? AND ?",
        (start, end),
    )
    outstanding = sum_query(
        db,
        "SELECT SUM(total_cents) AS total FROM invoices WHERE status IN ('issued', 'overdue')",
        (),
    )
    overdue = sum_query(
        db,
        "SELECT SUM(total_cents) AS total FROM invoices WHERE status = 'overdue'",
        (),
    )
    deposits_held = sum_query(
        db,
        "SELECT SUM(amount_cents) AS total FROM deposits",
        (),
    ) - sum_query(db, "SELECT SUM(amount_cents) AS total FROM deposit_applications", ())
    return {
        "invoiced_cents": invoiced,
        "collected_cents": collected,
        "collection_percent": _rate(collected, invoiced),
        "outstanding_cents": outstanding,
        "overdue_cents": overdue,
        "overdue_percent": _rate(overdue, outstanding),
        "deposits_held_cents": deposits_held,
    }


def quality(db: Database, start: str, end: str) -> Row:
    inspections = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM inspections"
        " WHERE substr(created_at, 1, 10) BETWEEN ? AND ? AND status = 'closed'",
        (start, end),
    )
    rejected = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM inspections"
        " WHERE substr(created_at, 1, 10) BETWEEN ? AND ? AND decision = 'reject'",
        (start, end),
    )
    defects = sum_query(
        db,
        "SELECT SUM(x.quantity) AS total FROM inspection_defects x"
        " JOIN inspections i ON i.id = x.inspection_id"
        " WHERE substr(i.created_at, 1, 10) BETWEEN ? AND ?",
        (start, end),
    )
    incidents = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM incidents WHERE substr(occurred_at, 1, 10) BETWEEN ? AND ?",
        (start, end),
    )
    open_actions = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM corrective_actions"
        " WHERE status NOT IN ('verified', 'cancelled')",
        (),
    )
    return {
        "inspections_closed": inspections,
        "inspections_rejected": rejected,
        "first_pass_yield_percent": _rate(inspections - rejected, inspections),
        "defects_recorded": defects,
        "incidents": incidents,
        "open_corrective_actions": open_actions,
    }


def people(db: Database, start: str, end: str) -> Row:
    staff = sum_query(db, "SELECT COUNT(*) AS total FROM staff WHERE status = 'active'", ())
    shifts = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM roster_shifts"
        " WHERE substr(starts_at, 1, 10) BETWEEN ? AND ? AND status != 'cancelled'",
        (start, end),
    )
    minutes = sum_query(
        db,
        "SELECT SUM(CAST((julianday(ends_at) - julianday(starts_at)) * 1440 AS INTEGER))"
        " AS total FROM roster_shifts"
        " WHERE substr(starts_at, 1, 10) BETWEEN ? AND ? AND status != 'cancelled'",
        (start, end),
    )
    leave_days = sum_query(
        db,
        "SELECT SUM(CAST(julianday(ends_on) - julianday(starts_on) + 1 AS INTEGER)) AS total"
        " FROM staff_leave WHERE status = 'approved' AND starts_on BETWEEN ? AND ?",
        (start, end),
    )
    expired_training = sum_query(
        db,
        "SELECT COUNT(*) AS total FROM training_records"
        " WHERE expires_on IS NOT NULL AND expires_on < ?",
        (end,),
    )
    return {
        "active_staff": staff,
        "shifts_rostered": shifts,
        "rostered_hours": round(minutes / 60, 1),
        "approved_leave_days": leave_days,
        "expired_training_records": expired_training,
    }


def utilities(db: Database, start: str, end: str) -> Row:
    rows = db.query(
        "SELECT bm.kind, SUM(bm.quantity_milli) AS quantity_milli,"
        " SUM(bm.cost_cents) AS cost_cents FROM batch_metering bm"
        " JOIN wash_batches b ON b.id = bm.batch_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ? GROUP BY bm.kind",
        (start, end),
    )
    kg_row = db.query_one(
        "SELECT COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS grams FROM wash_lines wl"
        " JOIN wash_batches b ON b.id = wl.batch_id JOIN items i ON i.id = wl.item_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ? AND b.status = 'done'",
        (start, end),
    )
    kg = int(kg_row["grams"]) / 1000 if kg_row else 0.0
    by_kind: dict[str, Row] = {}
    for row in rows:
        units = int(row["quantity_milli"]) / 1000
        by_kind[str(row["kind"])] = {
            "units": units,
            "cost_cents": row["cost_cents"],
            "units_per_kg": round(units / kg, 3) if kg else None,
            "cost_per_kg_cents": round(int(row["cost_cents"]) / kg, 2) if kg else None,
        }
    return {"kilograms_washed": round(kg, 1), "by_kind": by_kind}


def dashboard(db: Database, period_start: str, period_end: str) -> Row:
    start, end = v.parse_period(period_start, period_end)
    window = (start.isoformat(), end.isoformat())
    return {
        "period_start": window[0],
        "period_end": window[1],
        "operational": operational(db, *window),
        "financial": financial(db, *window),
        "quality": quality(db, *window),
        "people": people(db, *window),
        "utilities": utilities(db, *window),
    }


def compare(db: Database, start: str, end: str, prior_start: str, prior_end: str) -> Row:
    current = dashboard(db, start, end)
    prior = dashboard(db, prior_start, prior_end)
    deltas: dict[str, Row] = {}
    for section in ("operational", "financial", "quality", "people"):
        deltas[section] = {}
        for key, value in current[section].items():
            before = prior[section].get(key)
            if isinstance(value, (int, float)) and isinstance(before, (int, float)):
                deltas[section][key] = round(value - before, 2)
    return {"current": current, "prior": prior, "deltas": deltas}


@mutation
def snapshot_kpi(db: Database, actor: str, code: str, period_start: str, period_end: str) -> Row:
    code = v.require_code(code, "snapshot code")
    ensure_new_code(db, "kpi_snapshots", code, "snapshot code")
    metrics = dashboard(db, period_start, period_end)
    cursor = db.execute(
        "INSERT INTO kpi_snapshots (code, period_start, period_end, metrics, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            metrics["period_start"],
            metrics["period_end"],
            json.dumps(metrics, sort_keys=True),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "kpi.snapshot",
        "kpi_snapshot",
        cursor.lastrowid,
        {"period_start": period_start, "period_end": period_end},
    )
    return get_snapshot(db, code)


def get_snapshot(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db, "SELECT * FROM kpi_snapshots WHERE code = ?", code, "KPI snapshot", "snapshot code"
    )
    row["metrics"] = json.loads(str(row["metrics"]))
    return row


def list_snapshots(db: Database, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT code, period_start, period_end, actor, created_at FROM kpi_snapshots"
        " ORDER BY period_start DESC LIMIT ?",
        (limit,),
    )
