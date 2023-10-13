"""Energy audit: findings and recommendations from recorded data.

The audit reads what the round already persisted -- tariff coverage,
shift savings, heat payback, water blowdown, demand-response
performance, negative-cost abatement -- and turns each into a
finding with a severity and the number behind it. It recommends
only what the records support: no generic advice, no finding
without a figure. A clean audit is possible and means the recorded
estate is coherent, not that the plant is optimal.
"""

from __future__ import annotations

from typing import Any

from linenloop import tariffs
from linenloop import validation as v
from linenloop.db import Database


def _finding(severity: str, area: str, message: str, value: int) -> dict[str, Any]:
    return {"severity": severity, "area": area, "message": message, "value": value}


def audit(db: Database) -> dict[str, Any]:
    """Findings across tariffs, shifts, heat, water, DR and abatement."""
    findings: list[dict[str, Any]] = []
    for tariff in tariffs.list_tariffs(db, limit=10000):
        coverage = tariffs.tariff_coverage(db, str(tariff["code"]))
        if tariff["status"] == "draft" and not coverage["complete"]:
            findings.append(
                _finding(
                    "warn",
                    "tariff",
                    f"draft tariff {tariff['code']} leaves minutes unpriced",
                    int(coverage["gap_minutes"]),
                )
            )
    row = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(savings_cents), 0) AS saved"
        " FROM shift_plans WHERE savings_cents > 0"
    )
    if row and int(row["n"]):
        findings.append(
            _finding(
                "info",
                "load_shift",
                "shift plans record estimated savings (cents)",
                int(row["saved"]),
            )
        )
    row = db.query_one("SELECT COUNT(*) AS n FROM heat_recovery_runs WHERE payback_months IS NULL")
    if row and int(row["n"]):
        findings.append(
            _finding("warn", "heat_recovery", "heat assessments that never pay back", int(row["n"]))
        )
    row = db.query_one("SELECT COALESCE(SUM(blowdown_litres), 0) AS litres FROM water_reuse_runs")
    if row and int(row["litres"]):
        findings.append(
            _finding(
                "warn",
                "water_reuse",
                "blowdown litres charged against reuse savings",
                int(row["litres"]),
            )
        )
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM dr_events WHERE status = 'settled' AND performance_bps < 5000"
    )
    if row and int(row["n"]):
        findings.append(
            _finding(
                "fail", "demand_response", "settled events under half commitment", int(row["n"])
            )
        )
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM dr_events"
        " WHERE status IN ('scheduled', 'notified')"
        " AND window_end < datetime('now')"
    )
    if row and int(row["n"]):
        findings.append(
            _finding("warn", "demand_response", "events overdue unsettled", int(row["n"]))
        )
    row = db.query_one(
        "SELECT COALESCE(SUM(abatement_kg_per_year), 0) AS kg FROM abatement_measures"
        " WHERE status = 'proposed'"
    )
    if row and int(row["kg"]):
        findings.append(
            _finding(
                "info",
                "abatement",
                "proposed abatement awaiting approval (kg/year)",
                int(row["kg"]),
            )
        )
    severities = {
        name: sum(1 for f in findings if f["severity"] == name) for name in ("fail", "warn", "info")
    }
    return {"findings": findings, "counts": severities, "clean": not findings}


def batch_energy_costs(db: Database, period_start: str, period_end: str) -> list[dict[str, Any]]:
    """Metered utility cost per programme from batch metering.

    Joins ``batch_metering`` to finished wash batches; cost per kg
    uses load weight from wash lines, matching sustainability's
    intensity denominator so the two reports reconcile.
    """
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT b.program, bm.kind, SUM(bm.quantity_milli) AS quantity_milli,"
        " SUM(bm.cost_cents) AS cost_cents, COUNT(DISTINCT bm.batch_id) AS batches"
        " FROM batch_metering bm JOIN wash_batches b ON b.id = bm.batch_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY b.program, bm.kind ORDER BY b.program, bm.kind",
        (start.isoformat(), end.isoformat()),
    )
    loads = db.query(
        "SELECT b.program, COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams"
        " FROM wash_batches b LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ? GROUP BY b.program",
        (start.isoformat(), end.isoformat()),
    )
    load_by_program = {str(row["program"]): int(row["load_grams"]) for row in loads}
    result: list[dict[str, Any]] = []
    for row in rows:
        load_grams = load_by_program.get(str(row["program"]), 0)
        result.append(
            {
                **row,
                "load_grams": load_grams,
                "cost_per_kg_cents": (
                    int(row["cost_cents"]) * 1000 // load_grams if load_grams else None
                ),
            }
        )
    return result
