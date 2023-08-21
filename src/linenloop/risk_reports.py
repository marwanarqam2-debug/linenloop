"""Risk reporting: heat map, appetite breaches, review currency.

Every report reads the register in one grouped query -- the heat map
is a 5x5 likelihood/impact grid over residual scores of live risks,
appetite breaches compare residual scores with the per-category cap
the operator set, and review currency surfaces risks (and control
tests) whose dates have slipped. Closed risks are history and stay
out of all three.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.risk_common import as_of_date, band, percent
from linenloop.risk_register import RISK_CATEGORIES

_LIVE = "status IN ('open', 'monitoring', 'accepted')"


def heat_map(db: Database, category: str | None = None) -> dict[str, object]:
    """Residual likelihood x impact grid for live risks (all 25 cells)."""
    if category is not None:
        category = v.require_choice(category, RISK_CATEGORIES, "category")
    rows = db.query(
        "SELECT residual_likelihood AS likelihood, residual_impact AS impact,"  # noqa: S608
        " COUNT(*) AS risks FROM risk_entries"
        f" WHERE {_LIVE} AND (? IS NULL OR category = ?)"
        " GROUP BY residual_likelihood, residual_impact",
        (category, category),
    )
    counts = {(int(r["likelihood"]), int(r["impact"])): int(r["risks"]) for r in rows}
    cells: list[Row] = []
    for likelihood in range(5, 0, -1):
        for impact in range(1, 6):
            value = likelihood * impact
            cells.append(
                {
                    "likelihood": likelihood,
                    "impact": impact,
                    "score": value,
                    "band": band(value),
                    "risks": counts.get((likelihood, impact), 0),
                }
            )
    bands: dict[str, int] = {"low": 0, "medium": 0, "high": 0, "extreme": 0}
    for cell in cells:
        bands[str(cell["band"])] += int(cell["risks"])
    return {
        "category": category or "all",
        "total_risks": sum(counts.values()),
        "bands": bands,
        "cells": cells,
    }


def appetite_breaches(db: Database) -> list[Row]:
    """Live risks whose residual score exceeds their category appetite."""
    rows = db.query(
        "SELECT r.code, r.title, r.category, r.status,"  # noqa: S608
        " r.residual_likelihood * r.residual_impact AS residual_score,"
        " r.inherent_likelihood * r.inherent_impact AS inherent_score,"
        " a.max_residual_score AS appetite, s.code AS owner_code, r.review_due_on"
        " FROM risk_entries r JOIN risk_appetite a ON a.category = r.category"
        " LEFT JOIN staff s ON s.id = r.owner_staff_id"
        f" WHERE r.{_LIVE} AND r.residual_likelihood * r.residual_impact"
        " > a.max_residual_score"
        " ORDER BY residual_score DESC, r.code"
    )
    for row in rows:
        row["excess"] = int(row["residual_score"]) - int(row["appetite"])
        row["band"] = band(int(row["residual_score"]))
    return rows


def category_summary(db: Database) -> list[Row]:
    """Live-risk counts and score averages per category, appetite alongside."""
    rows = db.query(
        "SELECT r.category, COUNT(*) AS risks,"  # noqa: S608
        " SUM(CASE WHEN r.status = 'accepted' THEN 1 ELSE 0 END) AS accepted,"
        " AVG(r.inherent_likelihood * r.inherent_impact) AS avg_inherent,"
        " AVG(r.residual_likelihood * r.residual_impact) AS avg_residual,"
        " MAX(r.residual_likelihood * r.residual_impact) AS max_residual,"
        " a.max_residual_score AS appetite"
        " FROM risk_entries r LEFT JOIN risk_appetite a ON a.category = r.category"
        f" WHERE r.{_LIVE} GROUP BY r.category ORDER BY r.category"
    )
    for row in rows:
        row["avg_inherent"] = round(float(row["avg_inherent"]), 2)
        row["avg_residual"] = round(float(row["avg_residual"]), 2)
        appetite = row["appetite"]
        row["breaching"] = bool(appetite is not None and int(row["max_residual"]) > int(appetite))
    return rows


def review_currency(db: Database, as_of: str | None = None, within_days: int = 30) -> list[Row]:
    """Live risks due (or overdue) for review within the window."""
    v.require_int(within_days, "within days", 0, 3650)
    day = as_of_date(as_of)
    rows = db.query(
        "SELECT r.code, r.title, r.category, r.status, r.review_due_on,"  # noqa: S608
        " r.last_reviewed_on, s.code AS owner_code,"
        " r.residual_likelihood * r.residual_impact AS residual_score"
        " FROM risk_entries r LEFT JOIN staff s ON s.id = r.owner_staff_id"
        f" WHERE r.{_LIVE} AND r.review_due_on <= date(?, ?)"
        " ORDER BY r.review_due_on, r.code",
        (day.isoformat(), f"+{within_days} days"),
    )
    for row in rows:
        due = date.fromisoformat(str(row["review_due_on"]))
        row["days_until_due"] = (due - day).days
        row["overdue"] = due < day
    return rows


def control_health(db: Database, as_of: str | None = None) -> dict[str, object]:
    """Control counts by status/kind, failed and overdue tests, coverage."""
    day = as_of_date(as_of)
    by_status = db.query(
        "SELECT status, kind, COUNT(*) AS controls, AVG(effectiveness) AS avg_effectiveness"
        " FROM risk_controls GROUP BY status, kind ORDER BY status, kind"
    )
    for row in by_status:
        row["avg_effectiveness"] = round(float(row["avg_effectiveness"]), 2)
    problems = db.query(
        "SELECT c.code, c.kind, c.status, c.last_test_result, c.test_due_on,"
        " r.code AS risk_code FROM risk_controls c JOIN risk_entries r ON r.id = c.risk_id"
        " WHERE c.status != 'retired' AND (c.last_test_result = 'fail'"
        " OR (c.test_due_on IS NOT NULL AND c.test_due_on < ?))"
        " ORDER BY c.test_due_on IS NULL, c.test_due_on, c.code",
        (day.isoformat(),),
    )
    coverage = db.query_one(
        "SELECT COUNT(*) AS live_risks,"  # noqa: S608
        " SUM(CASE WHEN EXISTS (SELECT 1 FROM risk_controls c WHERE c.risk_id = r.id"
        "   AND c.status = 'active') THEN 1 ELSE 0 END) AS with_active_control"
        f" FROM risk_entries r WHERE r.{_LIVE}"
    )
    live = int(coverage["live_risks"]) if coverage else 0
    covered = int(coverage["with_active_control"] or 0) if coverage else 0
    return {
        "as_of": day.isoformat(),
        "by_status_kind": by_status,
        "problem_controls": problems,
        "live_risks": live,
        "risks_with_active_control": covered,
        "coverage_percent": percent(covered, live),
    }
