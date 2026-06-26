"""Bottleneck ranking, TOC steps, DBR buffers, throughput accounting."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from flow_seed import NETWORK, PROFILE, SECOND, adopted_plan, flow_world
from linenloop import (
    flow_bottlenecks,
    flow_dbr,
    flow_throughput,
    flow_toc,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError


def test_bottleneck_ranks_south_as_constraint(db: Database) -> None:
    flow_world(db)
    run = flow_bottlenecks.analyse_bottleneck(db, ACTOR, "BN-1", NETWORK, PROFILE, "2027-02-24")
    assert run["constraint_code"] == "SOUTH"
    assert run["constraint_utilisation_bps"] == 10000
    assert run["system_capacity_grams_per_hour"] == 1_750_000
    assert run["constraint_capacity_grams_per_hour"] == 500_000
    lines = {row["node_code"]: row for row in run["lines"]}
    assert [row["node_code"] for row in run["lines"]] == ["SOUTH", "NORTH", "EAST"]
    assert lines["NORTH"]["utilisation_bps"] == 8000
    assert lines["NORTH"]["wait_milli_minutes_per_tonne"] == 240_000
    assert lines["EAST"]["utilisation_bps"] == 4000
    assert lines["EAST"]["wait_milli_minutes_per_tonne"] == 160_000
    assert lines["SOUTH"]["queue_grams"] == 0
    assert lines["SOUTH"]["is_constraint"] == 1
    # The saturated constraint entered the history exactly once.
    history = flow_toc.list_constraint_history(db, NETWORK)
    assert [(row["node_code"], row["utilisation_bps"]) for row in history] == [("SOUTH", 10000)]
    flow_bottlenecks.analyse_bottleneck(db, ACTOR, "BN-2", NETWORK, PROFILE, "2027-02-25")
    assert len(flow_toc.list_constraint_history(db, NETWORK)) == 1


def test_bottleneck_against_adopted_plan_shows_moved_constraint(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    run = flow_bottlenecks.analyse_bottleneck(
        db, ACTOR, "BN-P", NETWORK, PROFILE, "2027-02-27", plan="PLAN-1"
    )
    assert run["constraint_utilisation_bps"] == 8000
    assert all(row["utilisation_bps"] == 8000 for row in run["lines"])
    with pytest.raises(NotFoundError, match="no such flow plan"):
        flow_bottlenecks.analyse_bottleneck(
            db, ACTOR, "BN-X", NETWORK, PROFILE, "2027-02-27", plan="NOPE"
        )


def test_toc_cycle_walks_five_steps_in_order(db: Database) -> None:
    flow_world(db)
    cycle = flow_toc.add_cycle(
        db, ACTOR, "TOC-1", NETWORK, "Relieve SOUTH", "SOUTH", "OPS", "2027-03-01"
    )
    assert cycle["current_step"] == "identify"
    assert [step["step"] for step in cycle["steps"]] == [
        "identify",
        "exploit",
        "subordinate",
        "elevate",
        "repeat",
    ]
    assert cycle["steps"][0]["due_on"] == "2027-03-15"
    with pytest.raises(ConflictError, match="one constraint at a time"):
        flow_toc.add_cycle(db, ACTOR, "TOC-2", NETWORK, "Second", "NORTH", "OPS", "2027-03-01")
    with pytest.raises(StateError, match="out of order"):
        flow_toc.complete_step(db, ACTOR, "TOC-1", "elevate", "2027-03-02", "Bought kit")
    for step, day in (
        ("identify", "2027-03-03"),
        ("exploit", "2027-03-10"),
        ("subordinate", "2027-03-17"),
        ("elevate", "2027-03-24"),
        ("repeat", "2027-03-31"),
    ):
        cycle = flow_toc.complete_step(db, ACTOR, "TOC-1", step, day, f"{step} done")
    assert cycle["status"] == "completed"
    assert cycle["current_step"] == "done"
    history = cycle["constraint_history"]
    assert history[0]["relieved_on"] == "2027-03-31"
    with pytest.raises(StateError, match="steps are closed"):
        flow_toc.complete_step(db, ACTOR, "TOC-1", "repeat", "2027-04-01", "again")


def test_constraint_history_direct_record(db: Database) -> None:
    flow_world(db)
    row = flow_toc.record_constraint(
        db,
        ACTOR,
        NETWORK,
        "EAST",
        "2027-02-01",
        9200,
        note="finishing backlog",
        relieved_on="2027-02-20",
    )
    assert row["node_code"] == "EAST" and row["relieved_on"] == "2027-02-20"
    with pytest.raises(StateError, match="before it was identified"):
        flow_toc.record_constraint(
            db, ACTOR, NETWORK, "EAST", "2027-02-10", 9000, relieved_on="2027-02-01"
        )


def test_dbr_policy_sizing_and_buffer_zones(db: Database) -> None:
    flow_world(db)
    policy = flow_dbr.add_policy(db, ACTOR, "DBR-1", NETWORK, "SOUTH", 120, 60, 60)
    assert policy["buffer_grams"] == 1_000_000
    assert policy["rope_grams"] == 500_000
    green = flow_dbr.check_buffer(db, "DBR-1", 250_000)
    assert green["penetration_bps"] == 2500 and green["zone"] == "green"
    assert green["releases_per_day"] == 10
    yellow = flow_dbr.check_buffer(db, "DBR-1", 500_000)
    assert yellow["zone"] == "yellow" and not yellow["overfull"]
    red = flow_dbr.check_buffer(db, "DBR-1", 1_500_000)
    assert red["penetration_bps"] == 15000 and red["zone"] == "red" and red["overfull"]
    with pytest.raises(ConflictError, match="already runs"):
        flow_dbr.add_policy(db, ACTOR, "DBR-2", NETWORK, "NORTH", 60, 30, 60)
    flow_dbr.set_policy_status(db, ACTOR, "DBR-1", "retired")
    with pytest.raises(ConflictError, match="rope minutes cannot exceed"):
        flow_dbr.add_policy(db, ACTOR, "DBR-2", NETWORK, "NORTH", 30, 60, 60)


def test_throughput_accounting_exact_cents(db: Database) -> None:
    flow_world(db)
    period = flow_throughput.add_period(
        db,
        ACTOR,
        "TP-W10",
        NETWORK,
        "2027-03-01",
        "2027-03-07",
        1_000_000,
        300_000,
        350_000,
        500_000,
        2_000_000,
        constraint_node="SOUTH",
    )
    assert period["throughput_cents"] == 700_000
    assert period["net_profit_cents"] == 200_000
    assert period["roi_bps"] == 1000
    assert period["inventory_turns_milli"] == 2000
    assert period["throughput_per_constraint_hour_milli_cents"] == 10_000_000
    with pytest.raises(ConflictError, match="second person"):
        flow_throughput.finalise_period(db, ACTOR, "TP-W10", "2027-03-08")
    with pytest.raises(StateError, match="before it ends"):
        flow_throughput.finalise_period(db, SECOND, "TP-W10", "2027-03-05")
    finalised = flow_throughput.finalise_period(db, SECOND, "TP-W10", "2027-03-08")
    assert finalised["status"] == "finalised"
    report = flow_throughput.throughput_report(db, NETWORK, "2027-03-01", "2027-03-31")
    assert report["finalised_periods"] == 1
    assert report["throughput_cents"] == 700_000
    assert report["throughput_to_expense_bps"] == 14000
    assert report["profitable"] is True
    with pytest.raises(ConflictError, match="negative"):
        flow_throughput.add_period(
            db,
            ACTOR,
            "TP-BAD",
            NETWORK,
            "2027-03-08",
            "2027-03-14",
            100,
            200,
            0,
            0,
            1000,
        )
