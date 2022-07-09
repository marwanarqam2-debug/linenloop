"""Customer credit scoring from observed payment behaviour.

No bureau data, no black box: the score is built from what this
business has actually seen -- how late invoices settle against terms,
how often they go overdue, how much of the current limit is in use,
and how much history exists to judge by. Every component is named in
the assessment so a customer (or an auditor) can see exactly why the
recommended limit is what it is. Applying a recommendation is a
separate, second-person act.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from linenloop import validation as v
from linenloop.billing import outstanding_cents
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.records import ensure_new_code, fetch_by_code

BANDS = ((85, "prime"), (70, "standard"), (50, "watch"), (0, "restricted"))


@dataclass(frozen=True)
class CreditScore:
    score: int
    band: str
    components: dict[str, int]
    recommended_limit_cents: int


def band_for(score: int) -> str:
    for floor, band in BANDS:
        if score >= floor:
            return band
    return "restricted"


def score_behaviour(
    *,
    invoices_settled: int,
    average_days_late: float,
    overdue_share_percent: float,
    utilisation_percent: float,
    current_limit_cents: int,
    monthly_revenue_cents: int,
) -> CreditScore:
    """Pure scoring: same behaviour, same score, every time."""
    components: dict[str, int] = {}
    # Punctuality: paying on terms is worth 40, a month late is worth 0.
    components["punctuality"] = max(0, min(40, round(40 - max(0.0, average_days_late) * 1.33)))
    # Reliability: share of invoices that ever went overdue, worth 30.
    components["reliability"] = max(
        0, min(30, round(30 * (1 - min(overdue_share_percent, 100) / 100)))
    )
    # Headroom: living at the limit signals strain, worth 15.
    components["headroom"] = max(0, min(15, round(15 * (1 - min(utilisation_percent, 100) / 100))))
    # History: a year of settled invoices earns the full 15.
    components["history"] = min(15, invoices_settled)
    score = sum(components.values())
    band = band_for(score)
    # Recommendation anchors on demonstrated monthly revenue, scaled by
    # band, and never jumps more than double the current limit at once.
    multiple = {"prime": 3.0, "standard": 2.0, "watch": 1.0, "restricted": 0.5}[band]
    recommended = int(monthly_revenue_cents * multiple)
    if current_limit_cents > 0:
        recommended = min(recommended, current_limit_cents * 2)
    if band == "restricted" and current_limit_cents > 0:
        recommended = min(recommended, current_limit_cents)
    return CreditScore(score, band, components, max(0, recommended))


def behaviour(db: Database, customer_code: str) -> Row:
    customer = get_customer(db, customer_code)
    settled = db.query(
        "SELECT i.due_on, MAX(p.paid_on) AS settled_on, i.total_cents FROM invoices i"
        " JOIN payments p ON p.invoice_id = i.id"
        " WHERE i.customer_id = ? AND i.status = 'paid' AND i.due_on IS NOT NULL"
        " GROUP BY i.id",
        (customer["id"],),
    )
    late_days = [
        (date.fromisoformat(str(row["settled_on"])) - date.fromisoformat(str(row["due_on"]))).days
        for row in settled
    ]
    issued = db.query_one(
        "SELECT COUNT(*) AS n FROM invoices WHERE customer_id = ? AND issued_on IS NOT NULL"
        " AND status != 'void'",
        (customer["id"],),
    )
    overdue = db.query_one(
        "SELECT COUNT(DISTINCT i.id) AS n FROM invoices i"
        " LEFT JOIN payments p ON p.invoice_id = i.id"
        " WHERE i.customer_id = ? AND i.due_on IS NOT NULL AND i.status != 'void'"
        " AND (i.status = 'overdue' OR p.paid_on > i.due_on)",
        (customer["id"],),
    )
    revenue = db.query_one(
        "SELECT COALESCE(SUM(total_cents), 0) AS total, COUNT(DISTINCT substr(issued_on, 1, 7))"
        " AS months FROM invoices WHERE customer_id = ? AND issued_on IS NOT NULL"
        " AND status != 'void'",
        (customer["id"],),
    )
    issued_count = int(issued["n"]) if issued else 0
    months = max(1, int(revenue["months"])) if revenue else 1
    limit = int(customer["credit_limit_cents"])
    outstanding = outstanding_cents(db, int(customer["id"]))
    return {
        "customer_code": customer_code,
        "invoices_settled": len(settled),
        "average_days_late": round(sum(late_days) / len(late_days), 2) if late_days else 0.0,
        "overdue_share_percent": round(100 * int(overdue["n"]) / issued_count, 2)
        if issued_count and overdue
        else 0.0,
        "current_limit_cents": limit,
        "outstanding_cents": outstanding,
        "utilisation_percent": round(100 * outstanding / limit, 2) if limit else 0.0,
        "monthly_revenue_cents": int(revenue["total"]) // months if revenue else 0,
        "payment_terms_days": customer["payment_terms_days"],
    }


@mutation
def assess_credit(db: Database, actor: str, code: str, customer_code: str, assessed_on: str) -> Row:
    code = v.require_code(code, "assessment code")
    ensure_new_code(db, "credit_assessments", code, "assessment code")
    customer = get_customer(db, customer_code)
    day = v.parse_date(assessed_on, "assessed date")
    facts = behaviour(db, customer_code)
    result = score_behaviour(
        invoices_settled=int(facts["invoices_settled"]),
        average_days_late=float(facts["average_days_late"]),
        overdue_share_percent=float(facts["overdue_share_percent"]),
        utilisation_percent=float(facts["utilisation_percent"]),
        current_limit_cents=int(facts["current_limit_cents"]),
        monthly_revenue_cents=int(facts["monthly_revenue_cents"]),
    )
    factors = {**facts, "components": result.components}
    cursor = db.execute(
        "INSERT INTO credit_assessments (code, customer_id, assessed_on, score, band,"
        " recommended_limit_cents, factors, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            day.isoformat(),
            result.score,
            result.band,
            result.recommended_limit_cents,
            json.dumps(factors, sort_keys=True),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "credit.assess",
        "credit_assessment",
        cursor.lastrowid,
        {"customer": customer_code, "score": result.score, "band": result.band},
    )
    return get_assessment(db, code)


def get_assessment(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT a.*, cu.code AS customer_code FROM credit_assessments a"
        " JOIN customers cu ON cu.id = a.customer_id WHERE a.code = ?",
        code,
        "credit assessment",
        "assessment code",
    )
    row["factors"] = json.loads(str(row["factors"]))
    return row


def latest_assessment(db: Database, customer_code: str) -> Row | None:
    customer = get_customer(db, customer_code)
    row = db.query_one(
        "SELECT code FROM credit_assessments WHERE customer_id = ?"
        " ORDER BY assessed_on DESC, id DESC LIMIT 1",
        (customer["id"],),
    )
    return get_assessment(db, str(row["code"])) if row else None


@mutation
def apply_recommended_limit(db: Database, actor: str, code: str) -> Row:
    """Apply an assessment's limit; the assessor cannot apply their own."""
    assessment = get_assessment(db, code)
    if assessment["actor"] == actor:
        raise StateError("the assessor cannot apply their own credit recommendation")
    db.execute(
        "UPDATE customers SET credit_limit_cents = ? WHERE id = ?",
        (assessment["recommended_limit_cents"], assessment["customer_id"]),
    )
    db.audit(
        actor,
        "credit.apply_limit",
        "customer",
        int(assessment["customer_id"]),
        {"assessment": code, "limit_cents": assessment["recommended_limit_cents"]},
    )
    return {
        "customer_code": assessment["customer_code"],
        "credit_limit_cents": assessment["recommended_limit_cents"],
        "band": assessment["band"],
        "score": assessment["score"],
    }


def credit_watchlist(db: Database) -> list[Row]:
    """Customers whose latest band is watch/restricted or who are over limit."""
    rows = db.query(
        "SELECT cu.code AS customer_code, cu.credit_limit_cents,"
        " (SELECT band FROM credit_assessments a WHERE a.customer_id = cu.id"
        "  ORDER BY assessed_on DESC, id DESC LIMIT 1) AS band,"
        " (SELECT score FROM credit_assessments a WHERE a.customer_id = cu.id"
        "  ORDER BY assessed_on DESC, id DESC LIMIT 1) AS score"
        " FROM customers cu WHERE cu.status != 'closed' ORDER BY cu.code"
    )
    watch: list[Row] = []
    for row in rows:
        customer = get_customer(db, str(row["customer_code"]))
        outstanding = outstanding_cents(db, int(customer["id"]))
        over = int(row["credit_limit_cents"]) > 0 and outstanding > int(row["credit_limit_cents"])
        if row["band"] in ("watch", "restricted") or over:
            watch.append({**row, "outstanding_cents": outstanding, "over_limit": over})
    return watch
