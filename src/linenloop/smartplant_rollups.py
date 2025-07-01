"""Time-series rollups and window statistics, exact integer arithmetic.

A rollup bucket (hour or day) stores sample count, sum, min, max and
mean of the calibrated milli-unit values -- all integers, the mean
by one half-away-from-zero division of the exact sum. No float is
stored or needed: variance is computed from the readings as an exact
rational ``(n*sum(x^2) - sum(x)^2) / n^2`` in Python integers and
the standard deviation is its integer square root, floored, in
milli-units. Percentiles are nearest-rank on the sorted values.

Only ``good`` readings aggregate. ``suspect`` readings are counted
per bucket and per window so their exclusion is visible, never
silent. Rollups are rebuilt, not incrementally patched: building a
range deletes and recomputes its buckets, so late (out-of-order)
readings land correctly and rebuilding twice is a no-op.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import pairwise
from math import isqrt

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.smartplant_common import (
    BUCKET_KINDS,
    audit,
    ceil_div,
    insert_child_row,
    list_rows,
    moment_text,
    parse_moment,
    ratio_bps,
    round_div,
    stamp,
)
from linenloop.smartplant_sensors import get_sensor

_ROLLUP_SELECT = (
    "SELECT x.*, s.code AS sensor_code, s.unit AS unit FROM smartplant_rollups x"
    " JOIN smartplant_sensors s ON s.id = x.sensor_id"
)


def _bucket_start(moment: datetime, bucket_kind: str) -> datetime:
    if bucket_kind == "hour":
        return moment.replace(minute=0, second=0)
    return moment.replace(hour=0, minute=0, second=0)


def _window(starts_at: str, ends_at: str) -> tuple[datetime, datetime]:
    start = parse_moment(starts_at, "window start")
    end = parse_moment(ends_at, "window end")
    if end <= start:
        raise ValidationError(f"window end must be after its start: {starts_at}..{ends_at}")
    return start, end


@mutation
def build_rollups(
    db: Database,
    actor: str,
    sensor_code: str,
    bucket_kind: str,
    starts_at: str,
    ends_at: str,
) -> dict[str, object]:
    """Rebuild hour/day buckets for one sensor over ``[starts_at, ends_at)``."""
    sensor = get_sensor(db, sensor_code)
    kind = v.require_choice(bucket_kind, BUCKET_KINDS, "bucket kind")
    start, end = _window(starts_at, ends_at)
    first_bucket = _bucket_start(start, kind)
    readings = db.query(
        "SELECT observed_at, value_milli, quality FROM smartplant_readings"
        " WHERE sensor_id = ? AND observed_at >= ? AND observed_at < ?"
        " ORDER BY observed_at",
        (sensor["id"], moment_text(start), moment_text(end)),
    )
    buckets: dict[str, dict[str, int]] = {}
    for reading in readings:
        moment = parse_moment(str(reading["observed_at"]), "observed_at")
        key = moment_text(_bucket_start(moment, kind))
        bucket = buckets.setdefault(key, {"count": 0, "sum": 0, "min": 0, "max": 0, "suspect": 0})
        if reading["quality"] != "good":
            bucket["suspect"] += 1
            continue
        value = int(reading["value_milli"])
        if bucket["count"] == 0:
            bucket["min"] = bucket["max"] = value
        else:
            bucket["min"] = min(bucket["min"], value)
            bucket["max"] = max(bucket["max"], value)
        bucket["count"] += 1
        bucket["sum"] += value
    db.execute(
        "DELETE FROM smartplant_rollups WHERE sensor_id = ? AND bucket_kind = ?"
        " AND bucket_start >= ? AND bucket_start < ?",
        (sensor["id"], kind, moment_text(first_bucket), moment_text(end)),
    )
    built = 0
    samples = 0
    suspect = 0
    for key in sorted(buckets):
        bucket = buckets[key]
        suspect += bucket["suspect"]
        if bucket["count"] == 0:
            continue  # suspect-only buckets carry no aggregate to store
        insert_child_row(
            db,
            "smartplant_rollups",
            {
                "sensor_id": sensor["id"],
                "bucket_kind": kind,
                "bucket_start": key,
                "sample_count": bucket["count"],
                "sum_milli": bucket["sum"],
                "min_milli": bucket["min"],
                "max_milli": bucket["max"],
                "mean_milli": round_div(bucket["sum"], bucket["count"]),
                "suspect_count": bucket["suspect"],
                "built_by": actor,
                "built_at": stamp(),
            },
        )
        built += 1
        samples += bucket["count"]
    audit(
        db,
        actor,
        "smartplant_rollup.build",
        "smartplant_sensor",
        int(sensor["id"]),
        {"code": sensor_code, "bucket_kind": kind, "buckets": built, "samples": samples},
    )
    return {
        "sensor_code": sensor_code,
        "bucket_kind": kind,
        "starts_at": moment_text(start),
        "ends_at": moment_text(end),
        "buckets_built": built,
        "samples": samples,
        "suspect_samples": suspect,
    }


def list_rollups(
    db: Database, sensor_code: str, bucket_kind: str | None = None, limit: int = 500
) -> list[Row]:
    sensor = get_sensor(db, sensor_code)
    cleaned = v.check_listing(limit, bucket_kind, BUCKET_KINDS)
    return list_rows(
        db,
        _ROLLUP_SELECT,
        "x.bucket_start, x.bucket_kind",
        limit,
        ("x.sensor_id", int(sensor["id"])),
        ("x.bucket_kind", cleaned),
    )


def series_stats(db: Database, sensor_code: str, starts_at: str, ends_at: str) -> dict[str, object]:
    """Exact window statistics plus gap/completeness analysis for one sensor.

    Gaps are intervals between consecutive good readings longer than
    the sensor's nominal sample interval; ``missed_samples`` counts
    the expected samples that never arrived. ``has_gaps`` is the
    CLI's negative answer. An empty window is a valid answer with
    zeroed aggregates, not an error -- the absence is the finding.
    """
    sensor = get_sensor(db, sensor_code)
    start, end = _window(starts_at, ends_at)
    readings = db.query(
        "SELECT observed_at, value_milli, quality, late FROM smartplant_readings"
        " WHERE sensor_id = ? AND observed_at >= ? AND observed_at < ?"
        " ORDER BY observed_at",
        (sensor["id"], moment_text(start), moment_text(end)),
    )
    good = [row for row in readings if row["quality"] == "good"]
    values = [int(row["value_milli"]) for row in good]
    interval = int(sensor["sample_interval_seconds"])
    gaps: list[dict[str, object]] = []
    missed_total = 0
    for previous, current in pairwise(good):
        delta = int(
            (
                parse_moment(str(current["observed_at"]), "observed_at")
                - parse_moment(str(previous["observed_at"]), "observed_at")
            ).total_seconds()
        )
        if delta > interval:
            missed = ceil_div(delta, interval) - 1
            missed_total += missed
            gaps.append(
                {
                    "after": previous["observed_at"],
                    "before": current["observed_at"],
                    "gap_seconds": delta,
                    "missed_samples": missed,
                }
            )
    window_seconds = int((end - start).total_seconds())
    expected = window_seconds // interval
    result: dict[str, object] = {
        "sensor_code": sensor_code,
        "unit": sensor["unit"],
        "starts_at": moment_text(start),
        "ends_at": moment_text(end),
        "sample_count": len(values),
        "suspect_count": len(readings) - len(good),
        "late_count": sum(int(row["late"]) for row in readings),
        "expected_samples": expected,
        "completeness_bps": ratio_bps(len(values), expected),
        "gaps": gaps,
        "gap_count": len(gaps),
        "missed_samples": missed_total,
        "has_gaps": bool(gaps),
    }
    if not values:
        result.update(
            sum_milli=0,
            min_milli=0,
            max_milli=0,
            mean_milli=0,
            median_milli=0,
            p95_milli=0,
            stddev_milli=0,
            first_milli=0,
            last_milli=0,
            delta_milli=0,
        )
        return result
    ordered = sorted(values)
    count = len(values)
    total = sum(values)
    middle = count // 2
    median = ordered[middle] if count % 2 else round_div(ordered[middle - 1] + ordered[middle], 2)
    p95 = ordered[ceil_div(95 * count, 100) - 1]
    variance_num = count * sum(value * value for value in values) - total * total
    result.update(
        sum_milli=total,
        min_milli=ordered[0],
        max_milli=ordered[-1],
        mean_milli=round_div(total, count),
        median_milli=median,
        p95_milli=p95,
        stddev_milli=isqrt(variance_num // (count * count)),
        first_milli=values[0],
        last_milli=values[-1],
        delta_milli=values[-1] - values[0],
    )
    return result


def bucket_span(bucket_kind: str) -> timedelta:
    """Width of one bucket; shared with health/report reasoning."""
    return timedelta(hours=1) if bucket_kind == "hour" else timedelta(days=1)
