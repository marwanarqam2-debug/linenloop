"""Discrete-event simulation core: clock, event queue, resources, RNG.

Everything here is pure and in-memory. Time is integer minutes from an
arbitrary origin: plant cycles, shifts and due times are all planned to
the minute, and integer time keeps a seeded run bit-for-bit reproducible
where float accumulation would make event order depend on rounding.
Events at the same minute fire in scheduling order (a sequence tie-break),
never in heap-arbitrary order, for the same reason.

Randomness only ever comes from :class:`RngStreams`, which derives a
named child seed deterministically from one master seed. Two streams
("arrivals", "losses") therefore cannot perturb each other when a model
grows a new source of randomness, and rerunning a seed replays exactly.

Statistics helpers return integer milli-units or basis points so results
stay JSON-able without float noise, matching the money/bps conventions
of the rest of the codebase.
"""

from __future__ import annotations

import hashlib
import heapq
import math
import random
import statistics
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from linenloop import validation as v
from linenloop.errors import StateError, ValidationError

MINUTES_PER_DAY = 1440


@dataclass(frozen=True)
class Event:
    """One scheduled happening; ``seq`` breaks same-minute ties FIFO."""

    time_minutes: int
    seq: int
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)


class EventQueue:
    """A min-heap of events ordered by (time, scheduling sequence)."""

    def __init__(self) -> None:
        self._heap: list[tuple[int, int, Event]] = []
        self._seq = 0

    def push(self, time_minutes: int, kind: str, payload: dict[str, Any] | None = None) -> Event:
        v.require_int(time_minutes, "event time", minimum=0)
        if not kind.strip():
            raise ValidationError("event kind must not be blank")
        event = Event(time_minutes, self._seq, kind, dict(payload or {}))
        self._seq += 1
        heapq.heappush(self._heap, (event.time_minutes, event.seq, event))
        return event

    def pop(self) -> Event:
        if not self._heap:
            raise StateError("cannot pop from an empty event queue")
        return heapq.heappop(self._heap)[2]

    def peek(self) -> Event | None:
        return self._heap[0][2] if self._heap else None

    def __len__(self) -> int:
        return len(self._heap)

    def __bool__(self) -> bool:
        return bool(self._heap)


class Simulation:
    """A clock plus an event queue, advanced event by event.

    The handler receives each event and may schedule further events;
    scheduling into the past is refused because it would silently break
    causality (a completion before its start) instead of failing loudly.
    """

    def __init__(self, start_minutes: int = 0) -> None:
        v.require_int(start_minutes, "start minutes", minimum=0)
        self.now = start_minutes
        self.queue = EventQueue()
        self.processed = 0

    def schedule_at(
        self, time_minutes: int, kind: str, payload: dict[str, Any] | None = None
    ) -> Event:
        if time_minutes < self.now:
            raise ValidationError(
                f"cannot schedule {kind} at {time_minutes}, before the clock ({self.now})"
            )
        return self.queue.push(time_minutes, kind, payload)

    def schedule(
        self, delay_minutes: int, kind: str, payload: dict[str, Any] | None = None
    ) -> Event:
        v.require_int(delay_minutes, "delay minutes", minimum=0)
        return self.schedule_at(self.now + delay_minutes, kind, payload)

    def step(self, handler: Callable[[Event], None]) -> Event | None:
        """Process the next event, or return None when the queue is dry."""
        if not self.queue:
            return None
        event = self.queue.pop()
        self.now = event.time_minutes
        self.processed += 1
        handler(event)
        return event

    def run(self, until_minutes: int, handler: Callable[[Event], None]) -> int:
        """Process every event at or before ``until_minutes``.

        Events beyond the horizon stay queued, so a caller can inspect
        what was still in flight when the window closed. The clock ends
        at the horizon even if the last event was earlier: utilisation
        denominators are the window, not the last activity.
        """
        v.require_int(until_minutes, "until minutes", minimum=0)
        if until_minutes < self.now:
            raise ValidationError("horizon must not be before the simulation clock")
        handled = 0
        while self.queue:
            nxt = self.queue.peek()
            if nxt is None or nxt.time_minutes > until_minutes:
                break
            self.step(handler)
            handled += 1
        self.now = until_minutes
        return handled


class RngStreams:
    """Named, independently seeded ``random.Random`` streams.

    The child seed is a hash of ``"<master>:<name>"``, not a draw from
    the master stream, so adding a stream never shifts the draws of the
    existing ones -- the property that keeps old scenario results
    comparable after the model grows.
    """

    def __init__(self, seed: int) -> None:
        v.require_int(seed, "seed")
        self.seed = seed
        self._streams: dict[str, random.Random] = {}

    def child_seed(self, name: str) -> int:
        cleaned = v.require_text(name, "stream name", 64)
        digest = hashlib.sha256(f"{self.seed}:{cleaned}".encode()).digest()
        return int.from_bytes(digest[:8], "big")

    def stream(self, name: str) -> random.Random:
        """The (cached) stream for ``name``; draws continue across calls."""
        cleaned = v.require_text(name, "stream name", 64)
        if cleaned not in self._streams:
            # S311: seeded simulation randomness, explicitly not crypto.
            self._streams[cleaned] = random.Random(self.child_seed(cleaned))  # noqa: S311
        return self._streams[cleaned]

    def fresh(self, name: str) -> random.Random:
        """A new stream for ``name`` replaying from its first draw."""
        return random.Random(self.child_seed(name))  # noqa: S311


class Resource:
    """A capacity-constrained resource with a FIFO waiting queue.

    ``capacity`` is parallel units (machines in a pool, operators on a
    shift). Busy time is accounted in unit-minutes from grant to
    release, and every grant records its wait, so utilisation and wait
    percentiles come from the same ledger. A ticket may hold at most
    one unit and may queue at most once; duplicates are refused rather
    than double-counted.
    """

    def __init__(self, name: str, capacity: int = 1) -> None:
        self.name = v.require_text(name, "resource name", 100)
        self.capacity = v.require_int(capacity, "capacity", 1, 100000)
        self._holders: dict[str, int] = {}  # ticket -> granted-at minute
        self._queue: list[tuple[str, int]] = []  # (ticket, requested-at)
        self.busy_minutes = 0
        self.completed = 0
        self.max_queue = 0
        self.wait_samples: list[int] = []

    @property
    def in_use(self) -> int:
        return len(self._holders)

    @property
    def queued(self) -> int:
        return len(self._queue)

    def acquire(self, now: int, ticket: str) -> bool:
        """Take a unit if one is free (and nobody waits); else queue.

        A free unit with a non-empty queue still queues the newcomer:
        jumping ahead would make wait statistics lie about fairness.
        """
        v.require_int(now, "now", minimum=0)
        ticket = v.require_text(ticket, "ticket", 100)
        if ticket in self._holders or any(t == ticket for t, _ in self._queue):
            raise StateError(f"ticket {ticket} already holds or awaits {self.name}")
        if self.in_use < self.capacity and not self._queue:
            self._grant(now, ticket, now)
            return True
        self._queue.append((ticket, now))
        self.max_queue = max(self.max_queue, len(self._queue))
        return False

    def release(self, now: int, ticket: str) -> str | None:
        """Free ``ticket``'s unit; grant the queue head, if any.

        Returns the ticket granted in its place, or None. The grant
        happens at the release minute, so back-to-back work has zero
        idle gap and the waiter's wait ends exactly then.
        """
        v.require_int(now, "now", minimum=0)
        if ticket not in self._holders:
            raise StateError(f"ticket {ticket} does not hold {self.name}")
        granted_at = self._holders.pop(ticket)
        if now < granted_at:
            raise ValidationError("release minute must not precede the grant minute")
        self.busy_minutes += now - granted_at
        self.completed += 1
        if self._queue and self.in_use < self.capacity:
            next_ticket, requested_at = self._queue.pop(0)
            self._grant(now, next_ticket, requested_at)
            return next_ticket
        return None

    def _grant(self, now: int, ticket: str, requested_at: int) -> None:
        self._holders[ticket] = now
        self.wait_samples.append(now - requested_at)

    def close_out(self, now: int) -> int:
        """Bank busy time for units still held at the horizon.

        Without this, a resource busy right up to the window edge would
        report utilisation only for finished work and look idle.
        Returns the number of units still held.
        """
        v.require_int(now, "now", minimum=0)
        for granted_at in self._holders.values():
            if now < granted_at:
                raise ValidationError("close-out minute must not precede a grant minute")
            self.busy_minutes += now - granted_at
        held = len(self._holders)
        self._holders = {ticket: now for ticket in self._holders}
        return held

    def utilisation_bps(self, window_minutes: int) -> int:
        """Busy unit-minutes over capacity-minutes in the window, in bps."""
        v.require_int(window_minutes, "window minutes", minimum=1)
        return bps_of(self.busy_minutes, self.capacity * window_minutes)

    def stats(self, window_minutes: int) -> dict[str, Any]:
        return {
            "name": self.name,
            "capacity": self.capacity,
            "busy_minutes": self.busy_minutes,
            "completed": self.completed,
            "still_held": self.in_use,
            "still_queued": self.queued,
            "max_queue": self.max_queue,
            "utilisation_bps": self.utilisation_bps(window_minutes),
            "wait_minutes": summary_stats(self.wait_samples),
        }


def bps_of(part: int, whole: int) -> int:
    """``part / whole`` in basis points, rounded half away from zero."""
    if whole == 0:
        raise ValidationError("basis points of a zero whole are undefined")
    scaled = part * 10000
    quotient, remainder = divmod(abs(scaled), abs(whole))
    if remainder * 2 >= abs(whole):
        quotient += 1
    return quotient if (scaled < 0) == (whole < 0) else -quotient


def ceil_div(numerator: int, denominator: int) -> int:
    """Ceiling division for non-negative numerators (capacity maths)."""
    v.require_int(numerator, "numerator", minimum=0)
    v.require_int(denominator, "denominator", minimum=1)
    return -(-numerator // denominator)


def percentile(values: Sequence[int], percent: int) -> int:
    """Nearest-rank percentile: the smallest value at or above the rank.

    Nearest-rank (rather than interpolation) keeps percentiles in the
    units observed -- a p90 wait of 37 minutes is a wait someone had.
    """
    v.require_int(percent, "percent", 0, 100)
    if not values:
        raise ValidationError("percentile of an empty sample is undefined")
    ordered = sorted(values)
    if percent == 0:
        return ordered[0]
    rank = math.ceil(percent / 100 * len(ordered))
    return ordered[max(1, rank) - 1]


def mean_milli(values: Iterable[int]) -> int:
    """Mean in milli-units, rounded; empty samples are refused."""
    sample = list(values)
    if not sample:
        raise ValidationError("mean of an empty sample is undefined")
    return round(statistics.fmean(sample) * 1000)


def stdev_milli(values: Iterable[int], *, sample: bool = True) -> int:
    """Standard deviation in milli-units (sample by default).

    A single observation has no measurable spread; it reports 0 rather
    than failing, because one finished job is a legitimate run.
    """
    sample_values = list(values)
    if not sample_values:
        raise ValidationError("stdev of an empty sample is undefined")
    if len(sample_values) == 1:
        return 0
    spread = statistics.stdev(sample_values) if sample else statistics.pstdev(sample_values)
    return round(spread * 1000)


def summary_stats(values: Sequence[int]) -> dict[str, Any]:
    """Count/mean/stdev/min/percentiles/max in milli-units where scaled."""
    if not values:
        return {
            "count": 0,
            "mean_milli": None,
            "stdev_milli": None,
            "min": None,
            "p10": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "max": None,
        }
    return {
        "count": len(values),
        "mean_milli": mean_milli(values),
        "stdev_milli": stdev_milli(values),
        "min": min(values),
        "p10": percentile(values, 10),
        "p50": percentile(values, 50),
        "p90": percentile(values, 90),
        "p95": percentile(values, 95),
        "max": max(values),
    }


def confidence_interval_milli(values: Sequence[int], z_milli: int = 1960) -> tuple[int, int]:
    """Normal-approximation CI for the mean, in milli-units.

    ``z_milli`` is the z multiplier times 1000 (1960 ~= 95%). With one
    observation the interval collapses to the mean: no spread is known,
    and inventing one would overstate what the run proved.
    """
    v.require_int(z_milli, "z milli", 1, 10000)
    if not values:
        raise ValidationError("confidence interval of an empty sample is undefined")
    centre = statistics.fmean(values)
    if len(values) == 1:
        return (round(centre * 1000), round(centre * 1000))
    margin = (z_milli / 1000) * statistics.stdev(values) / math.sqrt(len(values))
    return (round((centre - margin) * 1000), round((centre + margin) * 1000))
