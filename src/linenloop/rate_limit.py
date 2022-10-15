"""Rate limiting: an in-memory token bucket and persisted usage.

Two mechanisms for two jobs. ``RateLimiter`` is the fast in-process
token bucket a long-running server can consult without touching the
database. The persisted ``api_usage`` buckets are the record: one row
per key per minute, incremented by dispatch, so limits and usage
reports survive restarts and the CLI can answer "which key is
hammering us" after the fact. Dispatch uses the persisted path;
the bucket class is for embedders and tests with an injected clock.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError

DEFAULT_LIMIT_PER_MINUTE = 120


class RateLimiter:
    """Token bucket per key: ``limit_per_minute`` burst, steady refill.

    The clock is injectable (seconds, monotonic-style) so tests move
    time by assignment instead of sleeping. Buckets refill
    continuously at limit/60 tokens per second, capped at the limit,
    which allows a burst after idle but not a sustained overrun.
    """

    def __init__(
        self,
        limit_per_minute: int = DEFAULT_LIMIT_PER_MINUTE,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if limit_per_minute < 1:
            raise ValidationError(f"limit per minute must be at least 1: {limit_per_minute}")
        self.limit_per_minute = limit_per_minute
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}

    def _refilled(self, key: str, now: float) -> float:
        tokens, updated = self._buckets.get(key, (float(self.limit_per_minute), now))
        refill = (now - updated) * self.limit_per_minute / 60.0
        return min(float(self.limit_per_minute), tokens + max(0.0, refill))

    def allow(self, key: str, cost: int = 1) -> bool:
        """Consume ``cost`` tokens for ``key`` if available."""
        if cost < 1:
            raise ValidationError(f"cost must be at least 1: {cost}")
        now = self._clock()
        with self._lock:
            tokens = self._refilled(key, now)
            if tokens < cost:
                self._buckets[key] = (tokens, now)
                return False
            self._buckets[key] = (tokens - cost, now)
            return True

    def remaining(self, key: str) -> int:
        """Whole tokens currently available to ``key``."""
        now = self._clock()
        with self._lock:
            return int(self._refilled(key, now))

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._buckets.clear()
            else:
                self._buckets.pop(key, None)


def minute_bucket(at: str) -> str:
    """The ``YYYY-MM-DDTHH:MM`` bucket a moment falls in."""
    return v.parse_moment(at, "time").strftime("%Y-%m-%dT%H:%M")


@mutation
def record_usage(db: Database, key_code: str, at: str) -> Row:
    """Count one request for a key in its minute bucket.

    The key code doubles as the audit actor position (the mutation
    decorator requires one); usage itself is not audited per request
    -- the bucket row is the record, and auditing every API call
    would drown the trail the audit log exists to keep readable.
    """
    key_code = v.require_code(key_code, "api key code")
    bucket = minute_bucket(at)
    db.execute(
        "INSERT INTO api_usage (key_code, minute_bucket, request_count, created_at)"
        " VALUES (?, ?, 1, ?)"
        " ON CONFLICT(key_code, minute_bucket)"
        " DO UPDATE SET request_count = request_count + 1",
        (key_code, bucket, utc_now()),
    )
    row = db.query_one(
        "SELECT key_code, minute_bucket, request_count FROM api_usage"
        " WHERE key_code = ? AND minute_bucket = ?",
        (key_code, bucket),
    )
    return row or {"key_code": key_code, "minute_bucket": bucket, "request_count": 1}


def usage_in_minute(db: Database, key_code: str, at: str) -> int:
    row = db.query_one(
        "SELECT request_count FROM api_usage WHERE key_code = ? AND minute_bucket = ?",
        (v.require_code(key_code, "api key code"), minute_bucket(at)),
    )
    return int(row["request_count"]) if row else 0


def check_rate_limit(db: Database, key_code: str, limit_per_minute: int, at: str) -> dict[str, Any]:
    """Would one more request fit? Read-only; dispatch records after."""
    v.require_int(limit_per_minute, "limit per minute", 1, 100000)
    used = usage_in_minute(db, key_code, at)
    return {
        "key_code": key_code,
        "minute_bucket": minute_bucket(at),
        "used": used,
        "limit_per_minute": limit_per_minute,
        "allowed": used < limit_per_minute,
        "remaining": max(0, limit_per_minute - used),
    }


def consume(db: Database, key_code: str, limit_per_minute: int, at: str) -> dict[str, Any]:
    """Check-and-record as one step; the dispatch path.

    A refused request is not counted: counting refusals would keep a
    throttled client throttled by its own retries within the minute
    and inflate the usage report with work never done.
    """
    verdict = check_rate_limit(db, key_code, limit_per_minute, at)
    if verdict["allowed"]:
        row = record_usage(db, key_code, at)
        verdict["used"] = int(row["request_count"])
        verdict["remaining"] = max(0, limit_per_minute - int(row["request_count"]))
    return verdict


def usage_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Requests per key per day over an inclusive period, busiest first."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT key_code, substr(minute_bucket, 1, 10) AS day,"
        " SUM(request_count) AS requests, COUNT(*) AS active_minutes,"
        " MAX(request_count) AS peak_minute"
        " FROM api_usage WHERE substr(minute_bucket, 1, 10) BETWEEN ? AND ?"
        " GROUP BY key_code, day ORDER BY requests DESC, key_code, day",
        (start.isoformat(), end.isoformat()),
    )


def key_usage_totals(db: Database) -> list[Row]:
    """All-time persisted requests per key code."""
    return db.query(
        "SELECT key_code, SUM(request_count) AS requests,"
        " MIN(minute_bucket) AS first_bucket, MAX(minute_bucket) AS last_bucket"
        " FROM api_usage GROUP BY key_code ORDER BY requests DESC, key_code"
    )


@mutation
def prune_usage(db: Database, actor: str, before_date: str) -> Row:
    """Delete usage buckets before a date; returns how many went."""
    cutoff = v.parse_date(before_date, "before date").isoformat()
    cursor = db.execute("DELETE FROM api_usage WHERE substr(minute_bucket, 1, 10) < ?", (cutoff,))
    deleted = int(cursor.rowcount or 0)
    db.audit(actor, "api.usage_prune", "api_usage", None, {"before": cutoff, "deleted": deleted})
    return {"before_date": cutoff, "deleted_buckets": deleted}
