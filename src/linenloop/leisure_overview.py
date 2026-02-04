"""Leisure readiness digest: what an operations manager asks daily.

Counts live venues and fixtures in the coming week with their
towel demand, gym members against capacity, towel counts that
breached their loss limit in the last thirty days, turnaround
jobs overdue or delivered late with penalties owed, draft
charge runs, season passes nearing exhaustion, and peak plans
still short. ``ready`` is false exactly when a turnaround job
is overdue, a recent count breached its loss limit, or a draft
peak plan covering the coming week is short of stock -- the
states that mean next matchday is already in trouble, as
opposed to a full stadium, which is the business working.
Dates are explicit; nothing reads the clock.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.leisure_common import ratio_bps
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    return sum_query(db, sql, params)


def leisure_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date")
    week_end = (day + timedelta(days=7)).isoformat()
    month_start = (day - timedelta(days=30)).isoformat()
    overdue_jobs = _count(
        db,
        "SELECT COUNT(*) AS total FROM leisure_turnaround_jobs"
        " WHERE status IN ('collected', 'washing', 'ready')"
        " AND substr(due_at, 1, 10) < ?",
        (day.isoformat(),),
    )
    loss_breaches = _count(
        db,
        "SELECT COUNT(*) AS total FROM leisure_towel_counts"
        " WHERE status = 'recorded' AND exceeds_limit = 1"
        " AND counted_on >= ? AND counted_on <= ?",
        (month_start, day.isoformat()),
    )
    short_plans = _count(
        db,
        "SELECT COUNT(*) AS total FROM leisure_peak_plans"
        " WHERE status = 'draft' AND shortfall > 0"
        " AND period_start <= ? AND period_end >= ?",
        (week_end, day.isoformat()),
    )
    members = _count(
        db,
        "SELECT COUNT(*) AS total FROM leisure_memberships WHERE status = 'active'",
    )
    capacity = _count(
        db,
        "SELECT COALESCE(SUM(member_capacity), 0) AS total"
        " FROM leisure_gym_sites WHERE status = 'active'",
    )
    return {
        "as_of": day.isoformat(),
        "active_venues": _count(
            db, "SELECT COUNT(*) AS total FROM leisure_venues WHERE status = 'active'"
        ),
        "fixtures_next_7_days": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_fixtures"
            " WHERE status IN ('scheduled', 'confirmed')"
            " AND substr(starts_at, 1, 10) BETWEEN ? AND ?",
            (day.isoformat(), week_end),
        ),
        "fixture_demand_towels_next_7_days": _count(
            db,
            "SELECT COALESCE(SUM(demand_towels), 0) AS total FROM leisure_fixtures"
            " WHERE status IN ('scheduled', 'confirmed')"
            " AND substr(starts_at, 1, 10) BETWEEN ? AND ?",
            (day.isoformat(), week_end),
        ),
        "active_gym_sites": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_gym_sites WHERE status = 'active'",
        ),
        "active_members": members,
        "member_capacity": capacity,
        "member_utilisation_bps": ratio_bps(members, capacity),
        "active_towel_programmes": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_towel_programmes WHERE status = 'active'",
        ),
        "loss_breaches_last_30_days": loss_breaches,
        "towels_lost_last_30_days": _count(
            db,
            "SELECT COALESCE(SUM(lost_count), 0) AS total FROM leisure_towel_counts"
            " WHERE status = 'recorded' AND counted_on >= ? AND counted_on <= ?",
            (month_start, day.isoformat()),
        ),
        "open_turnaround_jobs": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_turnaround_jobs"
            " WHERE status IN ('collected', 'washing', 'ready')",
        ),
        "overdue_turnaround_jobs": overdue_jobs,
        "late_deliveries": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_turnaround_jobs"
            " WHERE status = 'delivered' AND late_minutes > 0",
        ),
        "penalty_cents_owed": _count(
            db,
            "SELECT COALESCE(SUM(penalty_cents), 0) AS total"
            " FROM leisure_turnaround_jobs WHERE status = 'delivered'",
        ),
        "draft_charge_runs": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_charge_runs WHERE status = 'draft'",
        ),
        "active_season_passes": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_season_passes WHERE status = 'active'",
        ),
        "passes_nearly_exhausted": _count(
            db,
            "SELECT COUNT(*) AS total FROM leisure_season_passes"
            " WHERE status = 'active' AND included_fixtures - used_count <= 1",
        ),
        "short_peak_plans_next_7_days": short_plans,
        "ready": overdue_jobs == 0 and loss_breaches == 0 and short_plans == 0,
    }
