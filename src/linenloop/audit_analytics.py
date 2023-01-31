"""Analytics over the audit log: who did what, and what looks odd.

Everything here is a read over ``audit_log`` with set-based SQL; the
only Python-side statistics are the volume z-scores, which need each
actor's own daily distribution. Timestamps are ISO text in UTC, so
day and hour buckets are ``substr`` slices and period filters compare
the date prefix -- no timezone conversion is invented after the fact.

"Unusual" is three separate, explainable signals rather than a score:
actions in the small hours (22:00-05:59 UTC), bursts of more than N
actions inside any ten-minute window, and actor-days whose volume is
at least three standard deviations above that actor's own daily mean
for the period (and at least ten actions, so a quiet actor's busy
morning is not an incident). Each finding names the actor and the
evidence; judgement stays with the reader.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ValidationError

# Grouping name -> the column expression it groups by. The dict is the
# allowlist: a caller string is only ever a key into it.
_GROUPINGS: dict[str, str] = {
    "actor": "actor",
    "action": "action",
    "entity": "entity",
}
GROUPINGS = tuple(_GROUPINGS)
GRANULARITIES = ("daily", "hourly")
OFF_HOURS_START = 22
OFF_HOURS_END = 6
BURST_WINDOW_MINUTES = 10
DEFAULT_BURST_THRESHOLD = 20
Z_SCORE_MILLI_THRESHOLD = 3000
MIN_OUTLIER_ACTIONS = 10


def _period(period_start: str, period_end: str) -> tuple[date, date]:
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 366:
        raise ValidationError("audit period must be at most 367 days")
    return start, end


def activity(
    db: Database,
    period_start: str,
    period_end: str,
    group_by: str = "actor",
    limit: int = 500,
) -> list[Row]:
    """Action volume grouped by actor, action or entity over a period."""
    start, end = _period(period_start, period_end)
    group_by = v.require_choice(group_by, GROUPINGS, "group by")
    v.require_int(limit, "limit", 1, 10000)
    column = _GROUPINGS[group_by]
    return db.query(
        f"SELECT {column} AS key, COUNT(*) AS actions,"  # noqa: S608
        " COUNT(DISTINCT actor) AS actors,"
        " COUNT(DISTINCT entity) AS entities,"
        " MIN(created_at) AS first_at, MAX(created_at) AS last_at"
        " FROM audit_log WHERE substr(created_at, 1, 10) BETWEEN ? AND ?"
        f" GROUP BY {column} ORDER BY actions DESC, key LIMIT ?",
        (start.isoformat(), end.isoformat(), limit),
    )


def volume(
    db: Database,
    period_start: str,
    period_end: str,
    granularity: str = "daily",
) -> list[Row]:
    """Action counts per day or hour, zero-filled across the period.

    Zero buckets are filled in Python so a quiet Sunday reads as 0,
    not as a missing row a chart would interpolate over. Hourly
    volume is capped at 31 days to keep the answer a table, not a
    dump.
    """
    start, end = _period(period_start, period_end)
    granularity = v.require_choice(granularity, GRANULARITIES, "granularity")
    if granularity == "hourly" and (end - start).days > 30:
        raise ValidationError("hourly volume covers at most 31 days")
    bucket = "substr(created_at, 1, 10)" if granularity == "daily" else "substr(created_at, 1, 13)"
    rows = db.query(
        f"SELECT {bucket} AS bucket, COUNT(*) AS actions,"  # noqa: S608
        " COUNT(DISTINCT actor) AS actors FROM audit_log"
        " WHERE substr(created_at, 1, 10) BETWEEN ? AND ? GROUP BY bucket",
        (start.isoformat(), end.isoformat()),
    )
    counts = {str(row["bucket"]): row for row in rows}
    result: list[Row] = []
    day = start
    while day <= end:
        if granularity == "daily":
            keys = [day.isoformat()]
        else:
            keys = [f"{day.isoformat()}T{hour:02d}" for hour in range(24)]
        for key in keys:
            row = counts.get(key)
            result.append(
                {
                    "bucket": key if granularity == "daily" else f"{key}:00",
                    "actions": int(row["actions"]) if row else 0,
                    "actors": int(row["actors"]) if row else 0,
                }
            )
        day += timedelta(days=1)
    return result


def top_actors(db: Database, period_start: str, period_end: str, limit: int = 10) -> list[Row]:
    """The busiest actors in a period, with their action spread."""
    start, end = _period(period_start, period_end)
    v.require_int(limit, "limit", 1, 1000)
    return db.query(
        "SELECT actor, COUNT(*) AS actions, COUNT(DISTINCT action) AS distinct_actions,"
        " COUNT(DISTINCT entity) AS entities,"
        " MIN(created_at) AS first_at, MAX(created_at) AS last_at"
        " FROM audit_log WHERE substr(created_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY actor ORDER BY actions DESC, actor LIMIT ?",
        (start.isoformat(), end.isoformat(), limit),
    )


def actors(
    db: Database, as_of: str | None = None, dormant_days: int = 90, limit: int = 500
) -> list[Row]:
    """Every actor ever seen: first/last activity and dormancy.

    An actor is dormant when their last action is more than
    ``dormant_days`` before ``as_of`` -- the list an access review
    works from. ``days_since_last`` is exact, so the boundary is
    auditable rather than a bare flag.
    """
    day = v.parse_date(as_of, "as-of date") if as_of else date.fromisoformat(utc_now()[:10])
    v.require_int(dormant_days, "dormant days", 0, 3650)
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT actor, COUNT(*) AS actions, MIN(created_at) AS first_at,"
        " MAX(created_at) AS last_at FROM audit_log GROUP BY actor"
        " ORDER BY last_at DESC, actor LIMIT ?",
        (limit,),
    )
    result: list[Row] = []
    for row in rows:
        last_day = date.fromisoformat(str(row["last_at"])[:10])
        since = (day - last_day).days
        result.append({**row, "days_since_last": since, "dormant": since > dormant_days})
    return result


def entity_timeline(
    db: Database,
    entity: str,
    entity_id: int | None = None,
    limit: int = 500,
) -> list[Row]:
    """Chronological audit entries for one entity (optionally one row).

    The stored detail JSON is parsed back; an unparseable detail is
    surfaced as ``{"raw": ...}`` rather than failing the timeline,
    because the entries around it are still evidence.
    """
    entity = v.require_text(entity, "entity", 100)
    if entity_id is not None:
        v.require_int(entity_id, "entity id", minimum=1)
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT id, actor, action, entity, entity_id, detail, created_at"
        " FROM audit_log WHERE entity = ? AND (? IS NULL OR entity_id = ?)"
        " ORDER BY created_at, id LIMIT ?",
        (entity, entity_id, entity_id, limit),
    )
    for row in rows:
        try:
            row["detail"] = json.loads(str(row["detail"]))
        except json.JSONDecodeError:
            row["detail"] = {"raw": row["detail"]}
    return rows


def _off_hours(db: Database, start: date, end: date) -> list[Row]:
    return db.query(
        "SELECT actor, COUNT(*) AS actions, MIN(created_at) AS first_at,"
        " MAX(created_at) AS last_at FROM audit_log"
        " WHERE substr(created_at, 1, 10) BETWEEN ? AND ?"
        " AND (CAST(substr(created_at, 12, 2) AS INTEGER) >= ?"
        "      OR CAST(substr(created_at, 12, 2) AS INTEGER) < ?)"
        " GROUP BY actor ORDER BY actions DESC, actor",
        (start.isoformat(), end.isoformat(), OFF_HOURS_START, OFF_HOURS_END),
    )


def _bursts(db: Database, start: date, end: date, threshold: int) -> list[Row]:
    """Windows holding more than ``threshold`` actions by one actor.

    A self-join counts, for each action, the same actor's actions in
    the following ten minutes. Overlapping candidate windows for one
    actor are then collapsed to the first (largest count kept), so a
    single burst reports once instead of once per action inside it.
    """
    rows = db.query(
        "SELECT a.actor AS actor, a.created_at AS window_start, COUNT(*) AS actions"
        " FROM audit_log a JOIN audit_log b"
        "   ON b.actor = a.actor"
        "  AND b.created_at >= a.created_at"
        "  AND datetime(b.created_at) <= datetime(a.created_at, ?)"
        " WHERE substr(a.created_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY a.id HAVING COUNT(*) > ?"
        " ORDER BY a.actor, a.created_at",
        (
            f"+{BURST_WINDOW_MINUTES} minutes",
            start.isoformat(),
            end.isoformat(),
            threshold,
        ),
    )
    bursts: list[Row] = []
    for row in rows:
        if bursts and bursts[-1]["actor"] == row["actor"]:
            previous = bursts[-1]
            gap = _parse_stamp(str(row["window_start"])) - _parse_stamp(
                str(previous["window_start"])
            )
            if gap <= timedelta(minutes=BURST_WINDOW_MINUTES):
                previous["actions"] = max(int(previous["actions"]), int(row["actions"]))
                continue
        bursts.append(
            {
                "actor": row["actor"],
                "window_start": row["window_start"],
                "window_minutes": BURST_WINDOW_MINUTES,
                "actions": int(row["actions"]),
            }
        )
    return bursts


def _parse_stamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _volume_outliers(db: Database, start: date, end: date) -> list[Row]:
    """Actor-days far above the actor's own daily mean for the period.

    Zero-action days count in the baseline: an actor who works
    weekdays only has a lower mean and a real spread, and a Saturday
    spike should be measured against that, not against weekdays
    alone. The z-score is reported in milli-units to stay integer.
    """
    rows = db.query(
        "SELECT actor, substr(created_at, 1, 10) AS day, COUNT(*) AS actions"
        " FROM audit_log WHERE substr(created_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY actor, day ORDER BY actor, day",
        (start.isoformat(), end.isoformat()),
    )
    days = (end - start).days + 1
    by_actor: dict[str, dict[str, int]] = {}
    for row in rows:
        by_actor.setdefault(str(row["actor"]), {})[str(row["day"])] = int(row["actions"])
    outliers: list[Row] = []
    for actor in sorted(by_actor):
        daily = by_actor[actor]
        counts = [daily.get((start + timedelta(days=i)).isoformat(), 0) for i in range(days)]
        mean = sum(counts) / days
        variance = sum((count - mean) ** 2 for count in counts) / days
        deviation = math.sqrt(variance)
        if deviation == 0:
            continue
        for offset, count in enumerate(counts):
            z_milli = round((count - mean) / deviation * 1000)
            if count >= MIN_OUTLIER_ACTIONS and z_milli >= Z_SCORE_MILLI_THRESHOLD:
                outliers.append(
                    {
                        "actor": actor,
                        "day": (start + timedelta(days=offset)).isoformat(),
                        "actions": count,
                        "baseline_mean_milli": round(mean * 1000),
                        "z_milli": z_milli,
                    }
                )
    return outliers


def unusual(
    db: Database,
    period_start: str,
    period_end: str,
    burst_threshold: int = DEFAULT_BURST_THRESHOLD,
) -> Row:
    """Off-hours, burst and volume-outlier findings for a period."""
    start, end = _period(period_start, period_end)
    v.require_int(burst_threshold, "burst threshold", 1, 100000)
    off_hours = _off_hours(db, start, end)
    bursts = _bursts(db, start, end, burst_threshold)
    outliers = _volume_outliers(db, start, end)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "off_hours_window": f"{OFF_HOURS_START:02d}:00-{OFF_HOURS_END:02d}:00 UTC",
        "burst_threshold": burst_threshold,
        "off_hours": off_hours,
        "bursts": bursts,
        "volume_outliers": outliers,
        "findings": len(off_hours) + len(bursts) + len(outliers),
    }
