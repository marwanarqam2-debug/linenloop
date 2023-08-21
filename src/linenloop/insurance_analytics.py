"""Insurance analytics: loss ratio, frequency, severity, ageing.

The loss ratio compares incurred claims (paid + reserve - recovered)
with earned premium: each policy's annual premium is pro-rated by the
days of its term falling inside the period, so a policy bought in
December does not flatter a full-year ratio. Frequency and severity
split the same incurred total into how often losses happen and how
big they are, by claim kind and by policy, because the fixes differ.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.risk_common import ageing_bucket, as_of_date, percent

_INCURRED = "(cc.paid_cents + cc.reserve_cents - cc.recovered_cents)"


def _earned_premium(db: Database, start: date, end: date) -> tuple[int, int]:
    """(earned premium cents, policy count) pro-rated over the period."""
    rows = db.query(
        "SELECT premium_cents, starts_on, ends_on FROM insurance_policies"
        " WHERE status IN ('active', 'expired', 'renewed')"
        " AND starts_on <= ? AND ends_on >= ?",
        (end.isoformat(), start.isoformat()),
    )
    earned = 0
    for row in rows:
        term_start = date.fromisoformat(str(row["starts_on"]))
        term_end = date.fromisoformat(str(row["ends_on"]))
        term_days = (term_end - term_start).days + 1
        overlap = (min(term_end, end) - max(term_start, start)).days + 1
        if term_days > 0 and overlap > 0:
            earned += round(int(row["premium_cents"]) * overlap / term_days)
    return earned, len(rows)


def loss_ratio(db: Database, period_start: str, period_end: str) -> Row:
    """Incurred claims in the period against earned premium."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        f"SELECT COUNT(*) AS claims, COALESCE(SUM({_INCURRED}), 0) AS incurred_cents,"  # noqa: S608
        " COALESCE(SUM(cc.paid_cents), 0) AS paid_cents,"
        " COALESCE(SUM(cc.reserve_cents), 0) AS reserve_cents,"
        " COALESCE(SUM(cc.recovered_cents), 0) AS recovered_cents,"
        " COALESCE(SUM(cc.excess_applied_cents), 0) AS excess_cents"
        " FROM corporate_insurance_claims cc"
        " WHERE cc.occurred_on BETWEEN ? AND ? AND cc.status != 'withdrawn'",
        (start.isoformat(), end.isoformat()),
    )
    row = row or {
        "claims": 0,
        "incurred_cents": 0,
        "paid_cents": 0,
        "reserve_cents": 0,
        "recovered_cents": 0,
        "excess_cents": 0,
    }
    earned, policies = _earned_premium(db, start, end)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "policies": policies,
        "earned_premium_cents": earned,
        **row,
        "loss_ratio_percent": percent(int(row["incurred_cents"]), earned),
    }


def frequency_severity(
    db: Database, period_start: str, period_end: str, by: str = "kind"
) -> list[Row]:
    """Claim counts and average incurred size, grouped by kind or policy."""
    start, end = v.parse_period(period_start, period_end)
    by = v.require_choice(by, ("kind", "policy"), "grouping")
    group = "cc.kind" if by == "kind" else "pol.code"
    rows = db.query(
        f"SELECT {group} AS grp, COUNT(*) AS claims,"  # noqa: S608
        f" COALESCE(SUM({_INCURRED}), 0) AS incurred_cents,"
        f" COALESCE(MAX({_INCURRED}), 0) AS largest_cents,"
        " SUM(CASE WHEN cc.status IN ('opened', 'notified', 'assessing')"
        "   THEN 1 ELSE 0 END) AS open_claims"
        " FROM corporate_insurance_claims cc"
        " JOIN insurance_policies pol ON pol.id = cc.policy_id"
        " WHERE cc.occurred_on BETWEEN ? AND ? AND cc.status != 'withdrawn'"
        f" GROUP BY {group} ORDER BY incurred_cents DESC, grp",
        (start.isoformat(), end.isoformat()),
    )
    months = max(1, round(((end - start).days + 1) / 30.4375))
    total_claims = sum(int(row["claims"]) for row in rows)
    for row in rows:
        claims = int(row["claims"])
        row["average_severity_cents"] = round(int(row["incurred_cents"]) / claims) if claims else 0
        row["claims_per_month"] = round(claims / months, 2)
        row["share_percent"] = percent(claims, total_claims)
    return rows


def claim_ageing(db: Database, as_of: str | None = None) -> list[Row]:
    """Open corporate claims in age buckets since the loss occurred."""
    day = as_of_date(as_of)
    rows = db.query(
        "SELECT cc.occurred_on, cc.claimed_cents, cc.reserve_cents, cc.status"
        " FROM corporate_insurance_claims cc"
        " WHERE cc.status IN ('opened', 'notified', 'assessing')"
    )
    buckets: dict[str, Row] = {}
    for name in ("not_due", "1_7_days", "8_30_days", "31_90_days", "over_90_days"):
        buckets[name] = {"bucket": name, "claims": 0, "claimed_cents": 0, "reserve_cents": 0}
    for row in rows:
        age = (day - date.fromisoformat(str(row["occurred_on"]))).days
        bucket = buckets[ageing_bucket(age)]
        bucket["claims"] = int(bucket["claims"]) + 1
        bucket["claimed_cents"] = int(bucket["claimed_cents"]) + int(row["claimed_cents"])
        bucket["reserve_cents"] = int(bucket["reserve_cents"]) + int(row["reserve_cents"])
    return list(buckets.values())


def open_claim_exposure(db: Database) -> Row:
    """Total open exposure: claimed, reserved and excess borne, by status."""
    rows = db.query(
        "SELECT status, COUNT(*) AS claims, SUM(claimed_cents) AS claimed_cents,"
        " SUM(reserve_cents) AS reserve_cents, SUM(paid_cents) AS paid_cents,"
        " SUM(excess_applied_cents) AS excess_cents"
        " FROM corporate_insurance_claims"
        " WHERE status IN ('opened', 'notified', 'assessing')"
        " GROUP BY status ORDER BY status"
    )
    return {
        "by_status": rows,
        "open_claims": sum(int(row["claims"]) for row in rows),
        "reserve_cents": sum(int(row["reserve_cents"] or 0) for row in rows),
        "claimed_cents": sum(int(row["claimed_cents"] or 0) for row in rows),
    }
