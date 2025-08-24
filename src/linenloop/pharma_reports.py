"""Pharma reports: readiness overview, billing, batch audit trail.

The overview is the morning question -- what is blocked, expiring or
overdue as of a stated date -- answered with aggregate queries, not
a query per record. Billing summarises released batches in a period
by programme and customer at their snapshotted totals, exact to the
cent. The audit trail for one batch gathers its own entries plus
those of its test results, investigations and deviations in one
query, so a batch's whole evidence chain reads in order.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.pharma_batches import get_batch


def _count(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def pharma_overview(db: Database, as_of: str) -> dict[str, object]:
    day = v.parse_date(as_of, "as of")
    horizon = v.date_text(v.add_days(day, 30))
    batches = {
        str(row["status"]): int(row["n"])
        for row in db.query(
            "SELECT status, COUNT(*) AS n FROM pharma_sterilisation_batches GROUP BY status"
        )
    }
    open_oos = _count(
        db,
        "SELECT COUNT(*) AS n FROM pharma_oos_investigations"
        " WHERE status IN ('open', 'investigating')",
        (),
    )
    open_major_deviations = _count(
        db,
        "SELECT COUNT(*) AS n FROM pharma_deviations"
        " WHERE status IN ('open', 'investigating')"
        " AND severity IN ('major', 'critical')",
        (),
    )
    overdue_capa = _count(
        db,
        "SELECT COUNT(*) AS n FROM pharma_capa_actions"
        " WHERE status IN ('open', 'in_progress') AND due_on < ?",
        (day.isoformat(),),
    )
    expiring_qualifications = _count(
        db,
        "SELECT COUNT(*) AS n FROM pharma_gowning_qualifications"
        " WHERE status = 'qualified' AND expires_on >= ? AND expires_on <= ?",
        (day.isoformat(), horizon),
    )
    expired_qualifications = _count(
        db,
        "SELECT COUNT(*) AS n FROM pharma_gowning_qualifications"
        " WHERE status = 'qualified' AND expires_on < ?",
        (day.isoformat(),),
    )
    expiring_sterile = _count(
        db,
        "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches"
        " WHERE status = 'released' AND sterile_expiry_on >= ?"
        " AND sterile_expiry_on <= ?",
        (day.isoformat(), horizon),
    )
    blockers: list[str] = []
    if open_oos:
        blockers.append(f"{open_oos} open out-of-spec investigation(s)")
    if open_major_deviations:
        blockers.append(f"{open_major_deviations} open major/critical deviation(s)")
    if overdue_capa:
        blockers.append(f"{overdue_capa} overdue capa action(s)")
    if expired_qualifications:
        blockers.append(f"{expired_qualifications} expired gowning qualification(s)")
    return {
        "as_of": day.isoformat(),
        "ready": not blockers,
        "blockers": blockers,
        "active_grades": _count(
            db,
            "SELECT COUNT(*) AS n FROM pharma_cleanroom_grades WHERE status = 'active'",
            (),
        ),
        "active_programmes": _count(
            db,
            "SELECT COUNT(*) AS n FROM pharma_programmes WHERE status = 'active'",
            (),
        ),
        "batches_by_status": batches,
        "quarantine_batches": batches.get("quarantine", 0),
        "open_oos_investigations": open_oos,
        "open_major_deviations": open_major_deviations,
        "overdue_capa_actions": overdue_capa,
        "qualifications_expiring_30d": expiring_qualifications,
        "qualifications_expired": expired_qualifications,
        "sterile_batches_expiring_30d": expiring_sterile,
    }


def billing_report(
    db: Database,
    period_start: str,
    period_end: str,
    customer_code: str | None = None,
) -> dict[str, object]:
    """Released-batch billing by programme; totals reconcile exactly."""
    start, end = v.parse_period(period_start, period_end)
    lines = db.query(
        "SELECT pr.code AS programme_code, cu.code AS customer_code,"
        " COUNT(*) AS batches, SUM(b.quantity_sets) AS quantity_sets,"
        " SUM(b.total_cents) AS total_cents"
        " FROM pharma_sterilisation_batches b"
        " JOIN pharma_programmes pr ON pr.id = b.programme_id"
        " JOIN customers cu ON cu.id = pr.customer_id"
        " WHERE b.status = 'released' AND b.released_on >= ? AND b.released_on <= ?"
        " AND (? IS NULL OR cu.code = ?)"
        " GROUP BY pr.code, cu.code ORDER BY cu.code, pr.code",
        (start.isoformat(), end.isoformat(), customer_code or None, customer_code or None),
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "lines": lines,
        "batches": sum(int(line["batches"]) for line in lines),
        "quantity_sets": sum(int(line["quantity_sets"]) for line in lines),
        "total_cents": sum(int(line["total_cents"]) for line in lines),
    }


def batch_audit_trail(db: Database, batch_code: str, limit: int = 500) -> list[Row]:
    """The batch's evidence chain from the audit log, in order."""
    v.require_int(limit, "limit", 1, 10000)
    batch = get_batch(db, batch_code)
    related: list[tuple[str, int]] = [("pharma_batch", int(batch["id"]))]
    for entity, table in (
        ("pharma_test_result", "pharma_test_results"),
        ("pharma_oos", "pharma_oos_investigations"),
        ("pharma_deviation", "pharma_deviations"),
    ):
        for row in db.query(
            f"SELECT id FROM {table} WHERE batch_id = ?",  # noqa: S608
            (batch["id"],),
        ):
            related.append((entity, int(row["id"])))
    clauses = " OR ".join("(entity = ? AND entity_id = ?)" for _ in related)
    params: list[object] = []
    for entity, entity_id in related:
        params.extend((entity, entity_id))
    # Clauses are fixed "(entity = ? AND entity_id = ?)" shapes; every
    # value is bound. Only their count varies.
    sql = (
        "SELECT id, actor, action, entity, entity_id, detail, created_at"  # noqa: S608
        f" FROM audit_log WHERE {clauses} ORDER BY id LIMIT ?"
    )
    return db.query(sql, (*params, limit))
