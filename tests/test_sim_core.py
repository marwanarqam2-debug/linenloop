"""Discrete-event core: queue order, resources, RNG streams, statistics."""

from __future__ import annotations

import math

import pytest

from linenloop.errors import StateError, ValidationError
from linenloop.sim_core import (
    EventQueue,
    Resource,
    RngStreams,
    Simulation,
)
from linenloop.sim_stats import (
    bps_of,
    ceil_div,
    confidence_interval_milli,
    mean_milli,
    percentile,
    stdev_milli,
    summary_stats,
)


def test_event_queue_orders_by_time_then_insertion() -> None:
    queue = EventQueue()
    queue.push(30, "c")
    queue.push(10, "a")
    queue.push(10, "b")
    assert [queue.pop().kind for _ in range(3)] == ["a", "b", "c"]
    assert len(queue) == 0
    assert not queue
    with pytest.raises(StateError):
        queue.pop()


def test_event_queue_rejects_bad_events() -> None:
    queue = EventQueue()
    with pytest.raises(ValidationError):
        queue.push(-1, "x")
    with pytest.raises(ValidationError):
        queue.push(0, "  ")


def test_simulation_runs_to_horizon_and_keeps_future_events() -> None:
    sim = Simulation()
    seen: list[str] = []
    sim.schedule_at(10, "early")
    sim.schedule_at(50, "late")
    handled = sim.run(20, lambda event: seen.append(event.kind))
    assert handled == 1
    assert seen == ["early"]
    assert sim.now == 20
    assert len(sim.queue) == 1
    assert sim.step(lambda event: seen.append(event.kind)) is not None
    assert seen == ["early", "late"]
    assert sim.now == 50
    assert sim.step(lambda event: None) is None


def test_simulation_handler_can_schedule_followups() -> None:
    sim = Simulation()
    seen: list[tuple[int, str]] = []

    def handle(event) -> None:  # type: ignore[no-untyped-def]
        seen.append((event.time_minutes, event.kind))
        if event.kind == "start":
            sim.schedule(15, "finish")

    sim.schedule_at(5, "start")
    sim.run(100, handle)
    assert seen == [(5, "start"), (20, "finish")]
    assert sim.processed == 2


def test_simulation_refuses_scheduling_into_the_past() -> None:
    sim = Simulation(start_minutes=10)
    with pytest.raises(ValidationError):
        sim.schedule_at(9, "past")
    with pytest.raises(ValidationError):
        sim.run(5, lambda event: None)


def test_resource_grants_queues_and_records_waits() -> None:
    resource = Resource("washers", capacity=2)
    assert resource.acquire(0, "a")
    assert resource.acquire(0, "b")
    assert not resource.acquire(5, "c")
    assert resource.queued == 1
    assert resource.max_queue == 1
    # Releasing a at t=30 grants c immediately; c waited 25 minutes.
    assert resource.release(30, "a") == "c"
    assert resource.wait_samples == [0, 0, 25]
    assert resource.busy_minutes == 30
    assert resource.completed == 1
    assert resource.release(40, "b") is None
    assert resource.release(50, "c") is None
    assert resource.busy_minutes == 30 + 40 + 20
    assert resource.utilisation_bps(100) == 4500  # 90 / (2*100)


def test_resource_fifo_fairness_and_duplicate_refusal() -> None:
    resource = Resource("dryer", capacity=1)
    assert resource.acquire(0, "a")
    assert not resource.acquire(1, "b")
    with pytest.raises(StateError):
        resource.acquire(2, "b")
    with pytest.raises(StateError):
        resource.acquire(2, "a")
    with pytest.raises(StateError):
        resource.release(3, "nobody")
    assert resource.release(10, "a") == "b"
    assert resource.wait_samples == [0, 9]


def test_resource_close_out_banks_busy_time_at_horizon() -> None:
    resource = Resource("ironer", capacity=1)
    resource.acquire(90, "a")
    assert resource.close_out(100) == 1
    assert resource.busy_minutes == 10
    assert resource.utilisation_bps(100) == 1000
    stats = resource.stats(100)
    assert stats["still_held"] == 1
    assert stats["completed"] == 0
    assert stats["wait_minutes"]["count"] == 1


def test_rng_streams_replay_exactly_and_independently() -> None:
    first = RngStreams(42)
    arrivals_first = [first.stream("arrivals").random() for _ in range(5)]
    # Drawing from another stream must not shift the arrivals stream.
    _ = [first.stream("losses").random() for _ in range(10)]
    arrivals_more = [first.stream("arrivals").random() for _ in range(5)]

    second = RngStreams(42)
    arrivals_replay = [second.stream("arrivals").random() for _ in range(10)]
    assert arrivals_first + arrivals_more == arrivals_replay

    different = RngStreams(43)
    assert [different.stream("arrivals").random() for _ in range(5)] != arrivals_first
    assert RngStreams(42).child_seed("arrivals") != RngStreams(42).child_seed("losses")
    assert RngStreams(42).fresh("arrivals").random() == arrivals_first[0]


def test_percentile_nearest_rank() -> None:
    values = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert percentile(values, 0) == 10
    assert percentile(values, 10) == 10
    assert percentile(values, 50) == 50
    assert percentile(values, 90) == 90
    assert percentile(values, 95) == 100
    assert percentile(values, 100) == 100
    with pytest.raises(ValidationError):
        percentile([], 50)
    with pytest.raises(ValidationError):
        percentile(values, 101)


def test_mean_stdev_and_summary_exact() -> None:
    assert mean_milli([1, 2, 3, 4]) == 2500
    # Sample stdev of 2,4,4,4,5,5,7,9 is sqrt(32/7) ~= 2.138.
    assert stdev_milli([2, 4, 4, 4, 5, 5, 7, 9]) == round(math.sqrt(32 / 7) * 1000)
    assert stdev_milli([7]) == 0
    summary = summary_stats([10, 20, 30])
    assert summary["count"] == 3
    assert summary["mean_milli"] == 20000
    assert summary["min"] == 10
    assert summary["p50"] == 20
    assert summary["max"] == 30
    empty = summary_stats([])
    assert empty["count"] == 0
    assert empty["mean_milli"] is None
    assert empty["p90"] is None


def test_confidence_interval_shrinks_with_sample_size() -> None:
    small = [90, 110] * 5
    large = [90, 110] * 500
    low_small, high_small = confidence_interval_milli(small)
    low_large, high_large = confidence_interval_milli(large)
    assert low_small < 100000 < high_small
    assert (high_large - low_large) < (high_small - low_small) // 5
    assert confidence_interval_milli([42]) == (42000, 42000)
    with pytest.raises(ValidationError):
        confidence_interval_milli([])


def test_bps_and_ceil_div() -> None:
    assert bps_of(1, 4) == 2500
    assert bps_of(1, 3) == 3333
    assert bps_of(2, 3) == 6667
    assert bps_of(-1, 4) == -2500
    assert bps_of(0, 5) == 0
    with pytest.raises(ValidationError):
        bps_of(1, 0)
    assert ceil_div(10, 3) == 4
    assert ceil_div(9, 3) == 3
    assert ceil_div(0, 3) == 0
    with pytest.raises(ValidationError):
        ceil_div(1, 0)
