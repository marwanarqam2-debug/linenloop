"""Churn risk: rule-based factors, each with points and a reason.

No model, no probability theatre: a published rule table. Every
factor that fires names the rule, the points it added, a sentence a
success manager can say out loud, and the evidence value behind it.
Points cap at 100. Assessments are stored so movement -- "this
customer went from medium to high in a quarter, and here is which
factors appeared" -- is a query, not a memory.

Rules look at contract horizon (ending soon with no renewal
proposed), health band, OTIF, open serious cases, overdue money,
payment lateness, usage decline against the prior window, silence
(no deliveries on an active contract), missing primary contacts,
overdue onboarding gate tasks, credit band and suspension.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, cast

from linenloop import validation as v
from linenloop.billing import outstanding_cents
from linenloop.credit import behaviour, latest_assessment
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.health_history import latest_snapshot
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.service_levels import measure_otif
from linenloop.success_common import churn_band

# (rule, points, description) -- the published table, in firing order.
RULES: tuple[tuple[str, int, str], ...] = (
    ("contract_ending_30", 25, "contract ends within 30 days, no renewal proposed"),
    ("contract_ending_90", 15, "contract ends within 90 days, no renewal proposed"),
    ("no_active_contract", 20, "no active contract"),
    ("health_critical", 25, "latest health band is critical"),
    ("health_at_risk", 18, "latest health band is at_risk"),
    ("health_watch", 8, "latest health band is watch"),
    ("otif_below_90", 15, "OTIF below 90% over the trailing 90 days"),
    ("otif_below_95", 7, "OTIF below 95% over the trailing 90 days"),
    ("open_critical_case", 15, "an open critical case"),
    ("open_major_cases", 8, "two or more open major cases"),
    ("overdue_invoices", 12, "invoices currently overdue"),
    ("payment_late", 8, "average payment more than 14 days late"),
    ("usage_decline", 15, "deliveries down 30%+ versus the prior 90 days"),
    ("delivery_silence", 12, "no delivered delivery in 60 days on an active contract"),
    ("no_primary_contact", 6, "no primary operations contact"),
    ("onboarding_gate_overdue", 10, "onboarding gate task overdue"),
    ("credit_restricted", 10, "latest credit band is restricted"),
    ("credit_watch", 5, "latest credit band is watch"),
    ("customer_suspended", 20, "customer is suspended"),
)
_POINTS = {rule: points for rule, points, _description in RULES}


def rule_catalogue() -> list[dict[str, Any]]:
    return [
        {"rule": rule, "points": points, "description": description}
        for rule, points, description in RULES
    ]


def _factor(rule: str, reason: str, evidence: object) -> dict[str, Any]:
    return {"rule": rule, "points": _POINTS[rule], "reason": reason, "evidence": evidence}


def assess_live(db: Database, customer_code: str, as_of: str | None = None) -> dict[str, Any]:
    """Compute churn factors now; stores nothing."""
    customer = get_customer(db, customer_code)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    cid = int(customer["id"])
    factors: list[dict[str, Any]] = []

    contracts = db.query(
        "SELECT c.code, c.status, c.ends_on,"
        " (SELECT COUNT(*) FROM contract_renewals r WHERE r.contract_id = c.id"
        "   AND r.status = 'proposed') AS proposed"
        " FROM contracts c WHERE c.customer_id = ? AND c.status IN ('active', 'paused')",
        (cid,),
    )
    active = [row for row in contracts if row["status"] == "active"]
    if not active:
        factors.append(_factor("no_active_contract", "no active contract on file", len(contracts)))
    ending = [
        row
        for row in active
        if row["ends_on"]
        and not int(row["proposed"])
        and day <= date.fromisoformat(str(row["ends_on"])) <= day + timedelta(days=90)
    ]
    if ending:
        soonest = min(ending, key=lambda row: str(row["ends_on"]))
        days_left = (date.fromisoformat(str(soonest["ends_on"])) - day).days
        rule = "contract_ending_30" if days_left <= 30 else "contract_ending_90"
        factors.append(
            _factor(
                rule,
                f"contract {soonest['code']} ends in {days_left} day(s) with no renewal proposed",
                {
                    "contract_code": soonest["code"],
                    "ends_on": soonest["ends_on"],
                    "days_left": days_left,
                },
            )
        )

    snapshot = latest_snapshot(db, customer_code)
    if snapshot is not None and snapshot["band"] in ("critical", "at_risk", "watch"):
        factors.append(
            _factor(
                f"health_{snapshot['band']}",
                f"latest health score {snapshot['score']} is {snapshot['band']}",
                {"snapshot_code": snapshot["code"], "score": snapshot["score"]},
            )
        )

    start = day - timedelta(days=89)
    otif = measure_otif(db, start.isoformat(), day.isoformat(), customer_code)
    otif_bps = cast("int | None", otif["otif_bps"])
    if otif_bps is not None and otif_bps < 9500:
        rule = "otif_below_90" if otif_bps < 9000 else "otif_below_95"
        factors.append(
            _factor(
                rule,
                f"OTIF {otif_bps / 100:.1f}% over {otif['deliveries']} deliveries",
                {"otif_bps": otif["otif_bps"], "deliveries": otif["deliveries"]},
            )
        )

    cases = db.query_one(
        "SELECT SUM(CASE WHEN severity = 'critical' THEN 1 ELSE 0 END) AS critical,"
        " SUM(CASE WHEN severity = 'major' THEN 1 ELSE 0 END) AS major"
        " FROM cases WHERE customer_id = ?"
        " AND status IN ('open', 'investigating', 'waiting_customer')",
        (cid,),
    )
    critical = int(cases["critical"] or 0) if cases else 0
    major = int(cases["major"] or 0) if cases else 0
    if critical:
        factors.append(_factor("open_critical_case", f"{critical} open critical case(s)", critical))
    if major >= 2:
        factors.append(_factor("open_major_cases", f"{major} open major cases", major))

    overdue = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(total_cents), 0) AS cents FROM invoices"
        " WHERE customer_id = ? AND status = 'overdue'",
        (cid,),
    )
    if overdue and int(overdue["n"]):
        factors.append(
            _factor(
                "overdue_invoices",
                f"{overdue['n']} overdue invoice(s) totalling {overdue['cents']} cents",
                {"invoices": int(overdue["n"]), "cents": int(overdue["cents"])},
            )
        )
    payment = behaviour(db, customer_code)
    if float(payment["average_days_late"]) > 14:
        factors.append(
            _factor(
                "payment_late",
                f"payments average {payment['average_days_late']} days late",
                payment["average_days_late"],
            )
        )

    usage = db.query_one(
        "SELECT"
        " SUM(CASE WHEN d.scheduled_on BETWEEN ? AND ? THEN 1 ELSE 0 END) AS current_window,"
        " SUM(CASE WHEN d.scheduled_on BETWEEN ? AND ? THEN 1 ELSE 0 END) AS prior_window,"
        " MAX(CASE WHEN d.status = 'delivered' THEN d.scheduled_on END) AS last_delivered"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " WHERE c.customer_id = ? AND d.status != 'cancelled'",
        (
            start.isoformat(),
            day.isoformat(),
            (start - timedelta(days=90)).isoformat(),
            (start - timedelta(days=1)).isoformat(),
            cid,
        ),
    )
    current = int(usage["current_window"] or 0) if usage else 0
    prior = int(usage["prior_window"] or 0) if usage else 0
    if prior >= 4 and current <= 0.7 * prior:
        factors.append(
            _factor(
                "usage_decline",
                f"deliveries fell from {prior} to {current} versus the prior 90 days",
                {"current": current, "prior": prior},
            )
        )
    last = usage["last_delivered"] if usage else None
    if active and (last is None or date.fromisoformat(str(last)) < day - timedelta(days=60)):
        factors.append(
            _factor(
                "delivery_silence",
                "no delivered delivery in the last 60 days"
                if last
                else "no delivery ever delivered",
                {"last_delivered_on": last},
            )
        )

    primary = db.query_one(
        "SELECT COUNT(*) AS n FROM contacts WHERE customer_id = ? AND role = 'operations'"
        " AND status = 'active' AND is_primary = 1",
        (cid,),
    )
    if not primary or not int(primary["n"]):
        factors.append(_factor("no_primary_contact", "no primary operations contact", 0))

    gate = db.query_one(
        "SELECT COUNT(*) AS n FROM onboarding_tasks t"
        " JOIN onboarding_plans p ON p.id = t.plan_id"
        " WHERE p.customer_id = ? AND p.status = 'active' AND t.gate = 1"
        " AND t.status IN ('pending', 'blocked') AND t.due_on < ?",
        (cid, day.isoformat()),
    )
    if gate and int(gate["n"]):
        factors.append(
            _factor(
                "onboarding_gate_overdue",
                f"{gate['n']} onboarding gate task(s) overdue",
                int(gate["n"]),
            )
        )

    credit = latest_assessment(db, customer_code)
    if credit is not None and credit["band"] in ("restricted", "watch"):
        factors.append(
            _factor(
                f"credit_{credit['band']}",
                f"credit band is {credit['band']}",
                {"assessment_code": credit["code"], "score": credit["score"]},
            )
        )
    if customer["status"] == "suspended":
        factors.append(_factor("customer_suspended", "customer account is suspended", "suspended"))

    points = min(100, sum(int(factor["points"]) for factor in factors))
    return {
        "customer_code": customer_code,
        "assessed_on": day.isoformat(),
        "points": points,
        "band": churn_band(points),
        "factors": sorted(factors, key=lambda f: -int(f["points"])),
        "outstanding_cents": outstanding_cents(db, cid),
    }


@mutation
def assess_churn(
    db: Database, actor: str, code: str, customer_code: str, assessed_on: str | None = None
) -> Row:
    code = v.require_code(code, "assessment code")
    ensure_new_code(db, "churn_assessments", code, "churn assessment")
    result = assess_live(db, customer_code, assessed_on)
    customer = get_customer(db, customer_code)
    cursor = db.execute(
        "INSERT INTO churn_assessments"
        " (code, customer_id, assessed_on, points, band, factors, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            result["assessed_on"],
            result["points"],
            result["band"],
            json.dumps(result["factors"], sort_keys=True),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "churn.assess",
        "churn_assessment",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "customer": customer_code,
            "points": result["points"],
            "band": result["band"],
        },
    )
    return get_assessment(db, code)


def get_assessment(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT a.*, cu.code AS customer_code FROM churn_assessments a"
        " JOIN customers cu ON cu.id = a.customer_id WHERE a.code = ?",
        code,
        "churn assessment",
        "assessment code",
    )
    row["factors"] = json.loads(str(row["factors"]))
    return row


def list_assessments(
    db: Database, customer_code: str | None = None, band: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if band is not None:
        band = v.require_choice(band, ("low", "medium", "high", "critical"), "band")
    rows = db.query(
        "SELECT a.*, cu.code AS customer_code FROM churn_assessments a"
        " JOIN customers cu ON cu.id = a.customer_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR a.band = ?)"
        " ORDER BY a.assessed_on DESC, a.id DESC LIMIT ?",
        (customer_code, customer_code, band, band, limit),
    )
    for row in rows:
        row["factors"] = json.loads(str(row["factors"]))
    return rows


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
