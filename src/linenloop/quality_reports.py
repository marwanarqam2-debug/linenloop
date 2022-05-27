"""Quality reporting over closed inspections.

Pareto first: the few defect codes that cause most rejections are where
process money goes. First-pass yield is reported by plant and item with
the lot counts beside the percent, because 100% of two lots and 100% of
two hundred are different claims and the report must not conflate them.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ValidationError


def _period(period_start: str, period_end: str) -> tuple[str, str]:
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before its start")
    return start.isoformat(), end.isoformat()


def defect_pareto(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Defect quantities ranked, with share and cumulative share."""
    start, end = _period(period_start, period_end)
    rows = db.query(
        "SELECT d.code AS defect_code, d.name, d.category, d.severity,"
        " SUM(x.quantity) AS quantity, COUNT(DISTINCT i.id) AS inspections"
        " FROM inspection_defects x"
        " JOIN inspections i ON i.id = x.inspection_id"
        " JOIN defect_codes d ON d.id = x.defect_code_id"
        " WHERE i.status = 'closed' AND i.inspected_on BETWEEN ? AND ?"
        " GROUP BY d.id ORDER BY quantity DESC, d.code",
        (start, end),
    )
    total = sum(int(row["quantity"]) for row in rows)
    cumulative = 0
    result: list[Row] = []
    for row in rows:
        cumulative += int(row["quantity"])
        result.append(
            {
                **row,
                "share_percent": round(100 * int(row["quantity"]) / total, 1) if total else 0.0,
                "cumulative_percent": round(100 * cumulative / total, 1) if total else 0.0,
            }
        )
    return result


def first_pass_yield(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Accepted share of closed lots, by plant and item."""
    start, end = _period(period_start, period_end)
    rows = db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code, COALESCE(it.code, '-') AS item_code,"
        " COUNT(*) AS lots,"
        " SUM(CASE WHEN i.decision = 'accept' THEN 1 ELSE 0 END) AS accepted,"
        " SUM(i.lot_size) AS pieces, SUM(i.sample_size) AS sampled"
        " FROM inspections i LEFT JOIN plants p ON p.id = i.plant_id"
        " LEFT JOIN items it ON it.id = i.item_id"
        " WHERE i.status = 'closed' AND i.inspected_on BETWEEN ? AND ?"
        " GROUP BY i.plant_id, i.item_id ORDER BY plant_code, item_code",
        (start, end),
    )
    return [
        {
            **row,
            "yield_percent": round(100 * int(row["accepted"]) / int(row["lots"]), 1),
        }
        for row in rows
    ]


def defect_rate(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Defects per thousand sampled pieces, by severity."""
    start, end = _period(period_start, period_end)
    sampled = db.query_one(
        "SELECT COALESCE(SUM(sample_size), 0) AS n FROM inspections"
        " WHERE status = 'closed' AND inspected_on BETWEEN ? AND ?",
        (start, end),
    )
    total_sampled = int(sampled["n"]) if sampled else 0
    rows = db.query(
        "SELECT d.severity, SUM(x.quantity) AS defects FROM inspection_defects x"
        " JOIN inspections i ON i.id = x.inspection_id"
        " JOIN defect_codes d ON d.id = x.defect_code_id"
        " WHERE i.status = 'closed' AND i.inspected_on BETWEEN ? AND ?"
        " GROUP BY d.severity ORDER BY defects DESC",
        (start, end),
    )
    return [
        {
            **row,
            "sampled": total_sampled,
            "per_thousand": (
                round(1000 * int(row["defects"]) / total_sampled, 2) if total_sampled else 0.0
            ),
        }
        for row in rows
    ]


def inspector_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Lots, rejections and defects found per inspector."""
    start, end = _period(period_start, period_end)
    return db.query(
        "SELECT i.inspector, COUNT(*) AS lots,"
        " SUM(CASE WHEN i.decision = 'reject' THEN 1 ELSE 0 END) AS rejected,"
        " COALESCE(SUM(x.quantity), 0) AS defects_found"
        " FROM inspections i LEFT JOIN inspection_defects x ON x.inspection_id = i.id"
        " WHERE i.status = 'closed' AND i.inspected_on BETWEEN ? AND ?"
        " GROUP BY i.inspector ORDER BY lots DESC, i.inspector",
        (start, end),
    )
