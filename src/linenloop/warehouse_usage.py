"""Semantic-layer usage tracking: who actually reads which metric.

Usage is recorded per metric, consumer and day and accumulates,
so a BI tool reporting its queries never double-counts a day it
reported twice -- the counts add, the row stays one. Only a
certified metric accepts usage: recording consumption of a draft
would let an ungoverned definition look adopted, and a
deprecated metric's consumers should be migrating, not querying.
The top and stale reports are the governance pair: what the
business relies on, and what was certified and then ignored.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import audit_row
from linenloop.warehouse_common import (
    party_code,
    require_count,
)
from linenloop.warehouse_metrics import get_metric, metric_detail


@mutation
def record_usage(
    db: Database,
    actor: str,
    metric_code: str,
    consumer: str,
    used_on: str,
    query_count: int,
    rows_returned: int = 0,
) -> Row:
    metric = get_metric(db, metric_code)
    if metric["status"] != "certified":
        raise StateError(
            f"metric {metric_code} is {metric['status']}; only a certified metric records usage"
        )
    consumer = party_code(consumer, "consumer code")
    day = v.parse_date(used_on, "used on").isoformat()
    queries = require_count(query_count, "query count", 1, 10_000_000)
    returned = require_count(rows_returned, "rows returned", 0, 10**12)
    db.execute(
        "INSERT INTO warehouse_metric_usage"
        " (metric_id, consumer, used_on, query_count, rows_returned)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (metric_id, consumer, used_on) DO UPDATE SET"
        " query_count = query_count + excluded.query_count,"
        " rows_returned = rows_returned + excluded.rows_returned",
        (metric["id"], consumer, day, queries, returned),
    )
    audit_row(
        db,
        actor,
        "warehouse_metric.usage",
        "warehouse_metric",
        int(metric["id"]),
        {"code": metric_code, "consumer": consumer, "queries": queries},
    )
    return metric_detail(db, metric_code)


def usage_top(db: Database, period_start: str, period_end: str, limit: int = 20) -> list[Row]:
    """Most-queried metrics in a period, ties broken by code."""
    start, end = v.parse_period(period_start, period_end)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT m.code AS metric_code, m.name AS metric_name, m.status AS status,"
        " SUM(u.query_count) AS queries, SUM(u.rows_returned) AS rows_returned,"
        " COUNT(DISTINCT u.consumer) AS consumers, MAX(u.used_on) AS last_used_on"
        " FROM warehouse_metric_usage u"
        " JOIN warehouse_metrics m ON m.id = u.metric_id"
        " WHERE u.used_on >= ? AND u.used_on <= ?"
        " GROUP BY m.id ORDER BY queries DESC, m.code LIMIT ?",
        (start.isoformat(), end.isoformat(), limit),
    )


def stale_metrics(db: Database, as_of: str, window_days: int = 90) -> list[Row]:
    """Certified metrics with no usage inside the window, oldest first."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    since = (day - timedelta(days=window_days)).isoformat()
    return db.query(
        "SELECT m.code AS metric_code, m.name AS metric_name,"
        " m.certified_on AS certified_on,"
        " COALESCE(MAX(u.used_on), '') AS last_used_on,"
        " COALESCE(SUM(u.query_count), 0) AS lifetime_queries"
        " FROM warehouse_metrics m"
        " LEFT JOIN warehouse_metric_usage u ON u.metric_id = m.id"
        " WHERE m.status = 'certified'"
        " GROUP BY m.id"
        " HAVING last_used_on = '' OR last_used_on < ?"
        " ORDER BY last_used_on, m.code",
        (since,),
    )
