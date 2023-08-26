"""Operational series for anomaly detection: supplied or extracted.

A series is labelled points in time order. Supplied points arrive as
``label=value`` pairs (or bare values, labelled by position).
Extracted series come from the operational record -- daily delivery
counts and pieces, daily invoiced/collected cents, meter-reading
consumption deltas, and any numeric KPI-snapshot metric by dotted
path. Daily series zero-fill missing days inside the window: a day
with no deliveries is a real zero, and dropping it would hide
exactly the outage the scan is looking for.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.telemetry import get_meter

SOURCES = ("supplied", "deliveries", "invoices", "payments", "meter", "kpi")
DAILY_METRICS = {
    "deliveries": ("count", "pieces"),
    "invoices": ("revenue_cents", "count"),
    "payments": ("collected_cents", "count"),
}


@dataclass(frozen=True)
class Point:
    label: str
    value: float


def parse_points(text: str) -> list[Point]:
    """Parse ``label=value,...`` or bare ``value,...`` supplied points."""
    points: list[Point] = []
    for index, part in enumerate(text.split(",")):
        token = part.strip()
        if not token:
            continue
        label, separator, raw = token.partition("=")
        if not separator:
            label, raw = str(index), token
        try:
            value = float(raw.strip())
        except ValueError:
            raise ValidationError(f"point is not a number: {part!r}") from None
        if not math.isfinite(value):
            raise ValidationError(f"point must be a finite number: {part!r}")
        points.append(Point(label.strip() or str(index), value))
    if not points:
        raise ValidationError("no points supplied")
    labels = [point.label for point in points]
    if len(set(labels)) != len(labels):
        raise ValidationError("point labels must be unique")
    return points


def _daily(db: Database, sql: str, start: date, end: date) -> list[Point]:
    rows = db.query(sql, (start.isoformat(), end.isoformat()))
    by_day = {str(row["day"]): float(row["total"] or 0) for row in rows}
    points: list[Point] = []
    day = start
    while day <= end:
        points.append(Point(day.isoformat(), by_day.get(day.isoformat(), 0.0)))
        day += timedelta(days=1)
    return points


_DAILY_SQL = {
    ("deliveries", "count"): (
        "SELECT scheduled_on AS day, COUNT(*) AS total FROM deliveries"
        " WHERE scheduled_on BETWEEN ? AND ? GROUP BY scheduled_on"
    ),
    ("deliveries", "pieces"): (
        "SELECT d.scheduled_on AS day, SUM(dl.quantity_actual) AS total"
        " FROM delivery_lines dl JOIN deliveries d ON d.id = dl.delivery_id"
        " WHERE dl.kind = 'deliver' AND d.status = 'delivered'"
        " AND d.scheduled_on BETWEEN ? AND ? GROUP BY d.scheduled_on"
    ),
    ("invoices", "revenue_cents"): (
        "SELECT issued_on AS day, SUM(total_cents) AS total FROM invoices"
        " WHERE issued_on BETWEEN ? AND ? AND status != 'void' GROUP BY issued_on"
    ),
    ("invoices", "count"): (
        "SELECT issued_on AS day, COUNT(*) AS total FROM invoices"
        " WHERE issued_on BETWEEN ? AND ? AND status != 'void' GROUP BY issued_on"
    ),
    ("payments", "collected_cents"): (
        "SELECT paid_on AS day, SUM(amount_cents) AS total FROM payments"
        " WHERE paid_on BETWEEN ? AND ? GROUP BY paid_on"
    ),
    ("payments", "count"): (
        "SELECT paid_on AS day, COUNT(*) AS total FROM payments"
        " WHERE paid_on BETWEEN ? AND ? GROUP BY paid_on"
    ),
}


def _meter_series(db: Database, meter_code: str, start: date, end: date) -> list[Point]:
    """Consumption per reading interval, in milli-units of the meter."""
    meter = get_meter(db, meter_code)
    rows = db.query(
        "SELECT read_at, cumulative_milli FROM meter_readings"
        " WHERE meter_id = ? AND substr(read_at, 1, 10) <= ? ORDER BY read_at",
        (meter["id"], end.isoformat()),
    )
    points: list[Point] = []
    previous: int | None = None
    for row in rows:
        cumulative = int(row["cumulative_milli"])
        day = str(row["read_at"])[:10]
        if previous is not None and day >= start.isoformat():
            points.append(Point(day, float(cumulative - previous)))
        previous = cumulative
    if len(points) < 2:
        raise ValidationError(
            f"meter {meter_code} has fewer than two consumption intervals in the window"
        )
    return points


def _kpi_series(db: Database, metric: str, start: date, end: date) -> list[Point]:
    """One numeric metric across KPI snapshots, by dotted path."""
    if not metric or any(not part.isidentifier() for part in metric.split(".")):
        raise ValidationError(f"KPI metric must be a dotted path: {metric!r}")
    rows = db.query(
        "SELECT code, period_start, metrics FROM kpi_snapshots"
        " WHERE period_start BETWEEN ? AND ? ORDER BY period_start, id",
        (start.isoformat(), end.isoformat()),
    )
    points: list[Point] = []
    for row in rows:
        node: Any = json.loads(str(row["metrics"]))
        for part in metric.split("."):
            if not isinstance(node, dict) or part not in node:
                raise ValidationError(f"KPI snapshot {row['code']} has no metric {metric}")
            node = node[part]
        if not isinstance(node, (int, float)) or isinstance(node, bool):
            raise ValidationError(
                f"KPI metric {metric} in snapshot {row['code']} is not numeric: {node!r}"
            )
        points.append(Point(str(row["period_start"]), float(node)))
    if not points:
        raise ValidationError("no KPI snapshots in the window")
    return points


def extract_series(
    db: Database,
    source: str,
    metric: str,
    period_start: str,
    period_end: str,
    meter_code: str | None = None,
) -> list[Point]:
    """Extract a labelled series from the operational record."""
    source = v.require_choice(source, SOURCES, "source")
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 3660:
        raise ValidationError("series window must be at most ten years")
    if source in DAILY_METRICS:
        metric = v.require_choice(metric, DAILY_METRICS[source], "metric")
        return _daily(db, _DAILY_SQL[(source, metric)], start, end)
    if source == "meter":
        if not meter_code:
            raise ValidationError("meter series need a meter code")
        return _meter_series(db, meter_code, start, end)
    if source == "kpi":
        return _kpi_series(db, metric, start, end)
    raise ValidationError("supplied series come from parse_points, not extraction")
