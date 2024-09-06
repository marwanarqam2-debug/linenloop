"""Network benchmarking and the network summary.

Benchmarks compare agreements over a stated period on one metric.
Only agreements with data in the period take part -- a missing
statement is not a zero -- and fewer than four participants refuse,
because quartiles of three plants identify them. The network view is
anonymised (rank, value, band; no codes or names); the per-agreement
view shows that agreement its own value, rank, percentile and the
network quartiles, still without naming anyone else. Quartiles are
nearest-rank, so every figure is a value some plant actually
reported; ranks are competition ranks (ties share the better rank).
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps, round_div
from linenloop.db import Database, Row
from linenloop.errors import StateError, ValidationError
from linenloop.franchise_agreements import get_agreement
from linenloop.franchise_audits import overdue_findings
from linenloop.franchise_common import nearest_rank, parse_on
from linenloop.franchise_fund import fund_balance_cents
from linenloop.franchise_lifecycle import expiring_agreements
from linenloop.franchise_payments import arrears

METRICS = ("revenue_base", "royalty_due", "total_due", "effective_rate_bps", "audit_score_bps")
MIN_PARTICIPANTS = 4


def _metric_values(db: Database, metric: str, start: str, end: str) -> list[Row]:
    if metric == "audit_score_bps":
        rows = db.query(
            "SELECT a.code AS agreement_code, au.score_bps AS value FROM franchise_audits au "
            "JOIN franchise_agreements a ON a.id = au.agreement_id "
            "WHERE au.status = 'completed' AND au.completed_on >= ? AND au.completed_on <= ? "
            "AND au.id = (SELECT au2.id FROM franchise_audits au2 "
            "WHERE au2.agreement_id = au.agreement_id AND au2.status = 'completed' "
            "AND au2.completed_on >= ? AND au2.completed_on <= ? "
            "ORDER BY au2.completed_on DESC, au2.id DESC LIMIT 1)",
            (start, end, start, end),
        )
        return [{"agreement_code": r["agreement_code"], "value": int(r["value"])} for r in rows]
    rows = db.query(
        "SELECT a.code AS agreement_code, SUM(s.base_cents) AS base, "
        "SUM(s.royalty_due_cents) AS royalty, SUM(s.total_due_cents) AS total "
        "FROM royalty_statements s JOIN franchise_agreements a ON a.id = s.agreement_id "
        "WHERE s.status IN ('issued', 'paid') AND s.period_start >= ? AND s.period_end <= ? "
        "GROUP BY a.code",
        (start, end),
    )
    values = []
    for row in rows:
        if metric == "revenue_base":
            value = int(row["base"])
        elif metric == "royalty_due":
            value = int(row["royalty"])
        elif metric == "total_due":
            value = int(row["total"])
        else:  # effective_rate_bps: royalty actually due over base reported
            if int(row["base"]) <= 0:
                continue
            value = ratio_bps(int(row["royalty"]), int(row["base"]))
        values.append({"agreement_code": row["agreement_code"], "value": value})
    return values


def _ranked(values: list[Row]) -> list[Row]:
    ordered = sorted(values, key=lambda r: (-int(r["value"]), str(r["agreement_code"])))
    sorted_values = sorted(int(r["value"]) for r in values)
    q1 = nearest_rank(sorted_values, 1, 4)
    median = nearest_rank(sorted_values, 1, 2)
    q3 = nearest_rank(sorted_values, 3, 4)
    n = len(values)
    for row in ordered:
        value = int(row["value"])
        row["rank"] = 1 + sum(1 for r in values if int(r["value"]) > value)
        below = sum(1 for r in values if int(r["value"]) < value)
        equal = sum(1 for r in values if int(r["value"]) == value)
        # Mid-tie percentile: ties split the positions they occupy.
        row["percentile_bps"] = round_div((2 * below + equal) * 10000, 2 * n)
        row["quartile_band"] = (
            "top_quartile"
            if value >= q3
            else "upper_middle"
            if value >= median
            else "lower_middle"
            if value >= q1
            else "bottom_quartile"
        )
    return ordered


def _values(db: Database, metric: str, period_start: str, period_end: str) -> list[Row]:
    metric = v.require_choice(metric, METRICS, "metric")
    start, end = v.parse_period(period_start, period_end)
    return _metric_values(db, metric, start.isoformat(), end.isoformat())


def _benchmark(db: Database, metric: str, period_start: str, period_end: str) -> list[Row]:
    values = _values(db, metric, period_start, period_end)
    if len(values) < MIN_PARTICIPANTS:
        raise StateError(
            f"benchmark {metric} has {len(values)} participant(s) in "
            f"{period_start}..{period_end}; quartiles need at least "
            f"{MIN_PARTICIPANTS} or they identify the plants"
        )
    return _ranked(values)


def benchmark_network(
    db: Database, metric: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Anonymised network table: ranks and values, never identities."""
    ranked = _benchmark(db, metric, period_start, period_end)
    values = sorted(int(r["value"]) for r in ranked)
    return {
        "metric": metric,
        "period_start": period_start,
        "period_end": period_end,
        "participants": len(ranked),
        "q1": nearest_rank(values, 1, 4),
        "median": nearest_rank(values, 1, 2),
        "q3": nearest_rank(values, 3, 4),
        "min": values[0],
        "max": values[-1],
        "rows": [
            {
                "rank": r["rank"],
                "value": r["value"],
                "percentile_bps": r["percentile_bps"],
                "quartile_band": r["quartile_band"],
            }
            for r in ranked
        ],
    }


def benchmark_for(
    db: Database, agreement_code: str, metric: str, period_start: str, period_end: str
) -> dict[str, object]:
    """One agreement against the network, naming nobody else."""
    get_agreement(db, agreement_code)
    # Missing own data is reported before the participant floor: it is
    # the more specific refusal, and missing is never read as zero.
    if not any(
        r["agreement_code"] == agreement_code for r in _values(db, metric, period_start, period_end)
    ):
        raise ValidationError(
            f"agreement {agreement_code} has no {metric} data in "
            f"{period_start}..{period_end}; missing is not zero"
        )
    ranked = _benchmark(db, metric, period_start, period_end)
    own = next(r for r in ranked if r["agreement_code"] == agreement_code)
    values = sorted(int(r["value"]) for r in ranked)
    return {
        "agreement_code": agreement_code,
        "metric": metric,
        "period_start": period_start,
        "period_end": period_end,
        "participants": len(ranked),
        "value": own["value"],
        "rank": own["rank"],
        "percentile_bps": own["percentile_bps"],
        "quartile_band": own["quartile_band"],
        "q1": nearest_rank(values, 1, 4),
        "median": nearest_rank(values, 1, 2),
        "q3": nearest_rank(values, 3, 4),
        "min": values[0],
        "max": values[-1],
    }


def compliance_summary(db: Database, as_of: str) -> dict[str, object]:
    day = parse_on(as_of, "as-of date")
    rows = db.query(
        "SELECT severity, status, COUNT(*) AS n FROM franchise_audit_findings "
        "GROUP BY severity, status"
    )
    counts = {f"{r['severity']}_{r['status']}": int(r["n"]) for r in rows}
    overdue = overdue_findings(db, as_of)
    audits = db.query(
        "SELECT outcome, COUNT(*) AS n FROM franchise_audits "
        "WHERE status = 'completed' GROUP BY outcome"
    )
    return {
        "as_of": day.isoformat(),
        "findings": counts,
        "overdue_count": len(overdue),
        "overdue_critical": sum(1 for r in overdue if r["severity"] == "critical"),
        "audit_outcomes": {str(r["outcome"]): int(r["n"]) for r in audits},
    }


def network_summary(db: Database, as_of: str) -> dict[str, object]:
    """The network at a date: parties, money owed, compliance, pipeline."""
    day = parse_on(as_of, "as-of date")

    def counts(table: str) -> dict[str, int]:
        rows = db.query(f"SELECT status, COUNT(*) AS n FROM {table} GROUP BY status")  # noqa: S608
        return {str(r["status"]): int(r["n"]) for r in rows}

    owed = arrears(db, as_of)
    compliance = compliance_summary(db, as_of)
    expiring = expiring_agreements(db, as_of, 180)
    grants = db.query_one(
        "SELECT COUNT(*) AS n FROM franchise_territory_grants WHERE status = 'active' "
        "AND starts_on <= ? AND COALESCE(ended_on, ends_on) >= ?",
        (day.isoformat(), day.isoformat()),
    )
    assignments = db.query_one(
        "SELECT COUNT(*) AS n FROM franchise_plant_assignments WHERE status = 'active' "
        "AND starts_on <= ? AND COALESCE(ended_on, ends_on) >= ?",
        (day.isoformat(), day.isoformat()),
    )
    return {
        "as_of": day.isoformat(),
        "franchisees": counts("franchisees"),
        "agreements": counts("franchise_agreements"),
        "active_grants": int(grants["n"]) if grants else 0,
        "active_plant_assignments": int(assignments["n"]) if assignments else 0,
        "arrears_count": owed["arrears_count"],
        "arrears_cents": owed["arrears_cents"],
        "marketing_fund_balance_cents": fund_balance_cents(db, day),
        "overdue_findings": compliance["overdue_count"],
        "overdue_critical_findings": compliance["overdue_critical"],
        "opening_projects": counts("franchise_opening_projects"),
        "expiring_within_180_days": [
            {
                "code": r["code"],
                "franchisee_code": r["franchisee_code"],
                "ends_on": r["ends_on"],
                "days_left": r["days_left"],
                "renewal_code": r["renewal_code"],
            }
            for r in expiring
        ],
    }
