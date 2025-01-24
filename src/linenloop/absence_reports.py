"""Absence reporting: Bradford factor, patterns, cost, cover success.

Split from :mod:`linenloop.absence_analytics` at the read seam:
recording cases and reporting on them change for different reasons.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.absence_analytics import CASE_SELECT, case_costs
from linenloop.db import Database, Row
from linenloop.workforce_common import (
    bps_of,
    bradford_band,
    bradford_factor,
    contract_minutes,
    overlap_days,
)


def _period_cases(db: Database, start: date, end: date) -> list[Row]:
    return db.query(
        f"{CASE_SELECT} WHERE a.status != 'cancelled' AND a.starts_on <= ? AND a.ends_on >= ?"
        " ORDER BY s.code, a.starts_on",
        (end.isoformat(), start.isoformat()),
    )


def bradford_report(
    db: Database, period_start: str, period_end: str, min_factor: int = 0
) -> list[Row]:
    """Bradford factor per person over a period, highest first.

    Spells count cases overlapping the period; days are calendar
    days clipped to the period, so a spell straddling the boundary
    contributes only its in-period days. People with no absence are
    omitted -- a factor of zero needs no conversation.
    """
    start, end = v.parse_period(period_start, period_end)
    v.require_int(min_factor, "minimum factor", 0, 100000000)
    buckets: dict[str, Row] = {}
    for case in _period_cases(db, start, end):
        bucket = buckets.setdefault(
            str(case["staff_code"]),
            {
                "staff_code": case["staff_code"],
                "name": case["staff_name"],
                "role": case["role"],
                "plant_code": case["plant_code"] or "-",
                "spells": 0,
                "days": 0,
            },
        )
        bucket["spells"] = int(bucket["spells"]) + 1
        bucket["days"] = int(bucket["days"]) + overlap_days(
            date.fromisoformat(str(case["starts_on"])),
            date.fromisoformat(str(case["ends_on"])),
            start,
            end,
        )
    rows = []
    for bucket in buckets.values():
        factor = bradford_factor(int(bucket["spells"]), int(bucket["days"]))
        rows.append({**bucket, "bradford_factor": factor, "band": bradford_band(factor)})
    rows = [row for row in rows if int(row["bradford_factor"]) >= min_factor]
    return sorted(rows, key=lambda r: (-int(r["bradford_factor"]), str(r["staff_code"])))


def absence_patterns(db: Database, period_start: str, period_end: str) -> Row:
    """When absence starts: by weekday, kind and month, with shares.

    Monday/Friday concentration is the classic pattern worth seeing;
    its share of spells is reported in basis points beside the raw
    counts so a small plant is not misread from percentages alone.
    """
    start, end = v.parse_period(period_start, period_end)
    cases = _period_cases(db, start, end)
    weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    by_weekday = {day: 0 for day in weekdays}
    by_kind: dict[str, int] = {}
    by_month: dict[str, int] = {}
    for case in cases:
        starts = date.fromisoformat(str(case["starts_on"]))
        by_weekday[weekdays[starts.weekday()]] += 1
        by_kind[str(case["kind"])] = by_kind.get(str(case["kind"]), 0) + 1
        month = str(case["starts_on"])[:7]
        by_month[month] = by_month.get(month, 0) + 1
    edge = by_weekday["mon"] + by_weekday["fri"]
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": len(cases),
        "by_weekday": by_weekday,
        "by_kind": dict(sorted(by_kind.items())),
        "by_month": dict(sorted(by_month.items())),
        "monday_friday_cases": edge,
        "monday_friday_bps": bps_of(edge, len(cases)),
    }


def absence_costs(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Cost of absence per plant and role over a period."""
    start, end = v.parse_period(period_start, period_end)
    buckets: dict[tuple[str, str], Row] = {}
    for case in _period_cases(db, start, end):
        key = (str(case["plant_code"] or "-"), str(case["role"]))
        bucket = buckets.setdefault(
            key,
            {
                "plant_code": key[0],
                "role": key[1],
                "cases": 0,
                "scheduled_minutes": 0,
                "cover_minutes": 0,
                "uncovered_minutes": 0,
                "wage_cost_cents": 0,
                "cover_cost_cents": 0,
                "total_cost_cents": 0,
            },
        )
        costs = case_costs(db, case)
        bucket["cases"] = int(bucket["cases"]) + 1
        for field in ("scheduled_minutes", "cover_minutes"):
            bucket[field] = int(bucket[field]) + int(case[field])
        cost_fields = (
            "uncovered_minutes",
            "wage_cost_cents",
            "cover_cost_cents",
            "total_cost_cents",
        )
        for field in cost_fields:
            bucket[field] = int(bucket[field]) + int(costs[field])
    return [buckets[key] for key in sorted(buckets)]


def cover_success(db: Database, period_start: str, period_end: str) -> Row:
    """How often absence got covered, by case and by minute.

    Resolved cases are covered, uncovered or closed; a still-reported
    case is pending, not a failure. Closed cases count as covered
    only when cover minutes were recorded, so closing an uncovered
    case cannot launder the rate.
    """
    start, end = v.parse_period(period_start, period_end)
    cases = _period_cases(db, start, end)
    resolved = [c for c in cases if c["status"] in ("covered", "uncovered", "closed")]
    covered = [c for c in resolved if int(c["cover_minutes"]) > 0]
    scheduled = sum(int(c["scheduled_minutes"]) for c in resolved)
    covered_minutes = sum(int(c["cover_minutes"]) for c in resolved)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": len(cases),
        "pending": len(cases) - len(resolved),
        "resolved": len(resolved),
        "covered_cases": len(covered),
        "uncovered_cases": len(resolved) - len(covered),
        "case_success_bps": bps_of(len(covered), len(resolved)),
        "scheduled_minutes": scheduled,
        "cover_minutes": covered_minutes,
        "minute_success_bps": bps_of(covered_minutes, scheduled),
    }


def absence_overview(db: Database, period_start: str, period_end: str) -> Row:
    """One-screen absence picture for a period."""
    costs = absence_costs(db, period_start, period_end)
    bradford = bradford_report(db, period_start, period_end)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": sum(int(row["cases"]) for row in costs),
        "total_cost_cents": sum(int(row["total_cost_cents"]) for row in costs),
        "uncovered_minutes": sum(int(row["uncovered_minutes"]) for row in costs),
        "high_bradford": sum(1 for row in bradford if row["band"] in ("high", "very_high")),
        **{
            key: value
            for key, value in cover_success(db, period_start, period_end).items()
            if key.endswith("_bps")
        },
    }


def absence_rate(db: Database, period_start: str, period_end: str) -> Row:
    """Scheduled minutes lost against contracted minutes, in bps.

    The denominator is active staff contract minutes pro-rated over
    the period, so the rate is comparable across plants and months
    of different lengths. Cases are counted whole, not clipped:
    scheduled minutes belong to the case that lost them.
    """
    start, end = v.parse_period(period_start, period_end)
    cases = _period_cases(db, start, end)
    lost = sum(int(case["scheduled_minutes"]) for case in cases)
    staff = db.query("SELECT weekly_contract_minutes FROM staff WHERE status = 'active'")
    contracted = sum(
        contract_minutes(int(row["weekly_contract_minutes"]), start, end) for row in staff
    )
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": len(cases),
        "lost_minutes": lost,
        "contracted_minutes": contracted,
        "absence_rate_bps": bps_of(lost, contracted),
    }


def trigger_reviews(db: Database, period_start: str, period_end: str) -> list[Row]:
    """People crossing a review trigger: high Bradford or 4+ spells.

    Either trigger alone earns a return-to-work conversation; the
    row names which fired so the conversation starts from facts.
    """
    rows: list[Row] = []
    for row in bradford_report(db, period_start, period_end):
        triggers = []
        if row["band"] in ("high", "very_high"):
            triggers.append(f"bradford {row['bradford_factor']} ({row['band']})")
        if int(row["spells"]) >= 4:
            triggers.append(f"{row['spells']} spells")
        if triggers:
            rows.append({**row, "triggers": "; ".join(triggers)})
    return rows
