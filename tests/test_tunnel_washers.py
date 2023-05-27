"""Tunnel washer model, registry and runs."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_machine, make_plant
from linenloop import tunnel_runs, tunnel_washers
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.laundry import create_batch
from linenloop.tunnel_model import (
    CompartmentSpec,
    TunnelSpec,
    capacity_report,
    occupancy,
    progression,
    required_transfer,
    what_if,
)


def spec(transfer: int = 120, dwell: int = 120) -> TunnelSpec:
    kinds = ["load", "prewash", "mainwash", "rinse", "extract"]
    dwells = [60, 90, dwell, 90, 100]
    return TunnelSpec(
        "TUN-1",
        transfer,
        60000,
        tuple(
            CompartmentSpec(i, kind.title(), kind, dwells[i - 1], 55000)
            for i, kind in enumerate(kinds, 1)
        ),
    )


def seed_tunnel(db: Database, transfer: int = 120) -> None:
    make_plant(db)
    make_machine(
        db,
        code="TW-1",
        kind="tunnel",
        capacity_grams=60000,
        programs="standard,whites_hot",
    )
    tunnel_washers.add_tunnel(db, ACTOR, "TUN-1", "TW-1", "Tunnel", transfer)
    for i, (name, kind, dwell) in enumerate(
        [
            ("Load", "load", 60),
            ("Prewash", "prewash", 90),
            ("Main", "mainwash", 120),
            ("Rinse", "rinse", 90),
            ("Extract", "extract", 100),
        ],
        1,
    ):
        tunnel_washers.add_compartment(db, ACTOR, "TUN-1", i, name, kind, dwell, 55000)


def test_capacity_exact_values() -> None:
    report = capacity_report(spec(), batch_grams=50000, shift_minutes=480)
    assert report["feasible"] is True
    assert report["bottleneck_position"] == 3
    assert report["bottleneck_dwell_seconds"] == 120
    assert report["effective_capacity_grams"] == 55000
    assert report["throughput_grams_per_hour"] == 1500000
    assert report["batches_per_hour_milli"] == 30000
    assert report["shift_throughput_grams"] == 12000000
    assert report["cycle_seconds"] == 600
    assert report["wip_grams"] == 250000
    assert report["load_utilisation_bps"] == 9091


def test_capacity_dwell_forces_slower_effective_transfer() -> None:
    report = capacity_report(spec(transfer=90), batch_grams=50000)
    assert report["feasible"] is False
    assert report["effective_transfer_seconds"] == 120
    assert report["dwell_headroom_seconds"] == -30
    assert report["throughput_grams_per_hour"] == 1500000
    assert "Main" in report["infeasible_reasons"][0]


def test_capacity_overload_and_blocked_are_infeasible() -> None:
    assert capacity_report(spec(), batch_grams=56000)["feasible"] is False
    blocked = TunnelSpec(
        "T",
        120,
        60000,
        (
            CompartmentSpec(1, "A", "load", 60, 55000, "blocked"),
            CompartmentSpec(2, "B", "rinse", 60, 55000),
        ),
    )
    report = capacity_report(blocked)
    assert report["feasible"] is False
    assert report["blocked_compartments"] == 1


def test_bypassed_compartment_leaves_the_line() -> None:
    bypassed = TunnelSpec(
        "T",
        120,
        60000,
        (
            CompartmentSpec(1, "A", "load", 60, 55000),
            CompartmentSpec(2, "B", "mainwash", 300, 55000, "bypassed"),
            CompartmentSpec(3, "C", "rinse", 60, 55000),
        ),
    )
    report = capacity_report(bypassed, batch_grams=50000)
    assert report["active_compartments"] == 2
    assert report["cycle_seconds"] == 240
    assert report["feasible"] is True


def test_progression_and_occupancy_exact() -> None:
    rows = progression(spec(), 3, batch_grams=50000)
    assert rows[0]["entry_offset_seconds"] == 0
    assert rows[0]["exit_offset_seconds"] == 600
    assert rows[2]["entry_offset_seconds"] == 240
    assert rows[2]["exit_offset_seconds"] == 840
    assert rows[2]["path"].startswith("1@240-360")
    ticks = occupancy(spec(), 7)
    assert ticks[0]["batches_in_tunnel"] == 1
    assert ticks[4]["batches_in_tunnel"] == 5
    assert ticks[5]["batches_exited"] == 1
    assert ticks[6]["occupants"] == "1:B7,2:B6,3:B5,4:B4,5:B3"


def test_what_if_grid_marks_best_feasible() -> None:
    rows = what_if(spec(), (90, 120, 150), (40000, 50000, 60000))
    best = [row for row in rows if row["is_best"]]
    assert len(best) == 1
    assert best[0]["transfer_seconds"] == 120
    assert best[0]["batch_grams"] == 50000
    assert best[0]["throughput_grams_per_hour"] == 1500000
    infeasible = [row for row in rows if not row["feasible"]]
    assert len(infeasible) == 5  # 90s row (3) + 60000g column at 120/150 (2)
    assert rows[0]["feasible"] is True


def test_required_transfer_backwards() -> None:
    ok = required_transfer(spec(), 1500000, batch_grams=50000)
    assert ok["max_transfer_seconds"] == 120
    assert ok["feasible"] is True
    too_fast = required_transfer(spec(), 3000000, batch_grams=50000)
    assert too_fast["max_transfer_seconds"] == 60
    assert too_fast["feasible"] is False


def test_validate_tunnel_rejects_gaps() -> None:
    gappy = TunnelSpec(
        "T",
        120,
        60000,
        (
            CompartmentSpec(1, "A", "load", 60, 55000),
            CompartmentSpec(3, "C", "rinse", 60, 55000),
        ),
    )
    with pytest.raises(ValidationError, match="without gaps"):
        capacity_report(gappy)


def test_registry_requires_tunnel_machine(db: Database) -> None:
    make_plant(db)
    make_machine(db, code="W-1", kind="washer")
    with pytest.raises(ConflictError, match="kind 'tunnel'"):
        tunnel_washers.add_tunnel(db, ACTOR, "TUN-1", "W-1", "Tunnel", 120)


def test_registry_capacity_and_duplicates(db: Database) -> None:
    seed_tunnel(db)
    assert tunnel_washers.get_tunnel(db, "TUN-1")["compartment_count"] == 5
    assert tunnel_washers.capacity(db, "TUN-1", 50000)["feasible"] is True
    with pytest.raises(ConflictError, match="already has a compartment"):
        tunnel_washers.add_compartment(db, ACTOR, "TUN-1", 3, "Again")
    with pytest.raises(ConflictError, match="already has a tunnel model"):
        tunnel_washers.add_tunnel(db, ACTOR, "TUN-2", "TW-1", "Second", 120)
    rows = tunnel_washers.list_tunnels(db, plant_code="NORTH", status="active")
    assert [row["code"] for row in rows] == ["TUN-1"]


def test_run_advances_batches_through_compartments(db: Database) -> None:
    seed_tunnel(db)
    run = tunnel_runs.create_run(db, ACTOR, "RUN-1", "TUN-1", "standard", 50000, batch_count=3)
    assert run["status"] == "planned"
    run = tunnel_runs.advance_run(db, ACTOR, "RUN-1", steps=1, at="2027-01-04T06:00")
    assert run["status"] == "running"
    assert [(b["sequence"], b["compartment_position"]) for b in run["batches"]] == [
        (1, 1),
        (2, 0),
        (3, 0),
    ]
    run = tunnel_runs.advance_run(db, ACTOR, "RUN-1", steps=2)
    assert [b["compartment_position"] for b in run["batches"]] == [3, 2, 1]
    run = tunnel_runs.advance_run(db, ACTOR, "RUN-1", steps=10)
    assert run["status"] == "done"
    assert all(b["status"] == "done" and b["transfers"] == 5 for b in run["batches"])
    assert run["batches"][0]["entered_at"] == "2027-01-04T06:00:00"
    with pytest.raises(StateError, match="done"):
        tunnel_runs.advance_run(db, ACTOR, "RUN-1")


def test_run_with_named_wash_batches(db: Database) -> None:
    seed_tunnel(db)
    create_batch(db, ACTOR, "WB-1", "standard", 50000, plant_code="NORTH")
    create_batch(db, ACTOR, "WB-2", "whites_hot", 50000, plant_code="NORTH")
    with pytest.raises(ConflictError, match="not standard"):
        tunnel_runs.create_run(
            db, ACTOR, "RUN-X", "TUN-1", "standard", 50000, batch_codes=("WB-2",)
        )
    run = tunnel_runs.create_run(
        db, ACTOR, "RUN-1", "TUN-1", "standard", 50000, batch_codes=("WB-1",)
    )
    assert run["batches"][0]["batch_code"] == "WB-1"


def test_run_refuses_infeasible_load_and_paused_tunnel(db: Database) -> None:
    seed_tunnel(db, transfer=90)  # faster than the 120s mainwash dwell
    with pytest.raises(ConflictError, match="cannot run this load"):
        tunnel_runs.create_run(db, ACTOR, "RUN-1", "TUN-1", "standard", 50000, batch_count=1)
    tunnel_washers.set_tunnel_status(db, ACTOR, "TUN-1", "paused")
    with pytest.raises(StateError, match="paused"):
        tunnel_runs.create_run(db, ACTOR, "RUN-2", "TUN-1", "standard", 50000, batch_count=1)


def test_compartment_blocked_while_occupied_refused(db: Database) -> None:
    seed_tunnel(db)
    tunnel_runs.create_run(db, ACTOR, "RUN-1", "TUN-1", "standard", 50000, batch_count=2)
    tunnel_runs.advance_run(db, ACTOR, "RUN-1")
    with pytest.raises(ConflictError, match="holds a batch"):
        tunnel_washers.set_compartment_status(db, ACTOR, "TUN-1", 1, "blocked")
    tunnel_runs.cancel_run(db, ACTOR, "RUN-1")
    row = tunnel_washers.set_compartment_status(db, ACTOR, "TUN-1", 1, "blocked")
    assert row["status"] == "blocked"
    assert tunnel_washers.capacity(db, "TUN-1")["feasible"] is False


def test_pause_with_open_run_refused(db: Database) -> None:
    seed_tunnel(db)
    tunnel_runs.create_run(db, ACTOR, "RUN-1", "TUN-1", "standard", 50000, batch_count=1)
    with pytest.raises(ConflictError, match="open run"):
        tunnel_washers.set_tunnel_status(db, ACTOR, "TUN-1", "paused")
    assert tunnel_runs.list_runs(db, tunnel_code="TUN-1", status="planned")
