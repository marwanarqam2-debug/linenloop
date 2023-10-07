"""Churn watchlist, risk movement and fleet-wide assessment."""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.churn import assess_churn
from linenloop.db import Database, Row, mutation


def watchlist(db: Database, min_band: str = "medium") -> list[Row]:
    """Latest assessment per customer at or above ``min_band``, worst first."""
    min_band = v.require_choice(min_band, ("low", "medium", "high", "critical"), "minimum band")
    floor = {"low": 0, "medium": 20, "high": 40, "critical": 65}[min_band]
    rows = db.query(
        "SELECT cu.code AS customer_code, cu.name AS customer_name, a.code AS assessment_code,"
        " a.assessed_on, a.points, a.band, a.factors FROM churn_assessments a"
        " JOIN customers cu ON cu.id = a.customer_id"
        " WHERE a.id = (SELECT id FROM churn_assessments WHERE customer_id = a.customer_id"
        "               ORDER BY assessed_on DESC, id DESC LIMIT 1)"
        " AND cu.status != 'closed' AND a.points >= ? ORDER BY a.points DESC, cu.code",
        (floor,),
    )
    for row in rows:
        factors = json.loads(str(row["factors"]))
        row["top_factor"] = factors[0]["rule"] if factors else ""
        row["factor_count"] = len(factors)
        del row["factors"]
    return rows


def risk_movement(db: Database, customer_code: str | None = None) -> list[Row]:
    """Latest versus previous assessment per customer, biggest riser first."""
    rows = db.query(
        "SELECT cu.code AS customer_code, a.code, a.assessed_on, a.points, a.band, a.factors,"
        " ROW_NUMBER() OVER (PARTITION BY a.customer_id"
        "                    ORDER BY a.assessed_on DESC, a.id DESC) AS rn"
        " FROM churn_assessments a JOIN customers cu ON cu.id = a.customer_id"
        " WHERE (? IS NULL OR cu.code = ?)",
        (customer_code, customer_code),
    )
    by_customer: dict[str, list[Row]] = {}
    for row in rows:
        if int(row["rn"]) <= 2:
            by_customer.setdefault(str(row["customer_code"]), []).append(row)
    movement: list[Row] = []
    for code, pair in by_customer.items():
        latest = pair[0]
        previous = pair[1] if len(pair) > 1 else None
        latest_rules = {f["rule"] for f in json.loads(str(latest["factors"]))}
        previous_rules = (
            {f["rule"] for f in json.loads(str(previous["factors"]))} if previous else set()
        )
        movement.append(
            {
                "customer_code": code,
                "assessed_on": latest["assessed_on"],
                "points": latest["points"],
                "band": latest["band"],
                "previous_points": previous["points"] if previous else None,
                "previous_band": previous["band"] if previous else None,
                "delta": int(latest["points"]) - int(previous["points"]) if previous else None,
                "new_factors": sorted(latest_rules - previous_rules),
                "cleared_factors": sorted(previous_rules - latest_rules),
            }
        )
    return sorted(movement, key=lambda row: -(row["delta"] if row["delta"] is not None else -999))


@mutation
def assess_all(
    db: Database, actor: str, code_prefix: str, as_of: str | None = None
) -> dict[str, Any]:
    """Assess every non-closed customer, storing one row each.

    Codes are ``<prefix>-<customer>``; a customer whose code already
    exists is skipped and named, so re-running a fleet assessment
    never overwrites the earlier run it should be compared against.
    """
    prefix = v.require_code(code_prefix, "code prefix")
    customers = db.query("SELECT code FROM customers WHERE status != 'closed' ORDER BY code")
    assessed: list[Row] = []
    skipped: list[str] = []
    for customer in customers:
        code = f"{prefix}-{customer['code']}"
        if db.query_one("SELECT id FROM churn_assessments WHERE code = ?", (code,)):
            skipped.append(str(customer["code"]))
            continue
        assessed.append(assess_churn(db, actor, code, str(customer["code"]), as_of))
    return {
        "assessed": [
            {
                "customer_code": row["customer_code"],
                "code": row["code"],
                "points": row["points"],
                "band": row["band"],
            }
            for row in assessed
        ],
        "skipped": skipped,
        "high_or_critical": sum(1 for row in assessed if row["band"] in ("high", "critical")),
    }
