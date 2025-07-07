"""Smart-plant digital twin: structure, snapshots, bottleneck, what-if."""

from __future__ import annotations

import pytest

from linenloop import smartplant_twin, smartplant_twin_flow
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from smartplant_seed import ACTOR, twin


def test_twin_structure_boundaries(db: Database) -> None:
    twin(db)
    nodes = smartplant_twin.list_nodes(db, "NORTH")
    assert [row["code"] for row in nodes] == ["SORT", "WASH", "DRY", "IRON", "PACK"]
    with pytest.raises(ConflictError, match="at sequence 2"):
        smartplant_twin.add_node(db, ACTOR, "WASH2", "NORTH", "Wash 2", "wash", 2, 600)
    with pytest.raises(ValidationError, match="does not run forward"):
        smartplant_twin.add_link(db, ACTOR, "IRON", "WASH")
    with pytest.raises(ConflictError, match="already exists"):
        smartplant_twin.add_link(db, ACTOR, "SORT", "WASH")
    # Shares out of SORT already total the whole flow.
    with pytest.raises(ConflictError, match="over the whole flow"):
        smartplant_twin.add_link(db, ACTOR, "SORT", "DRY", share_bps=1)
    links = smartplant_twin.list_links(db, "NORTH")
    assert [(row["from_node_code"], row["transfer_minutes"]) for row in links] == [
        ("SORT", 10),
        ("WASH", 5),
        ("DRY", 15),
        ("IRON", 5),
    ]


def test_bottleneck_analysis_exact(db: Database) -> None:
    twin(db)
    result = smartplant_twin_flow.bottleneck_analysis(db, "NORTH", 900)
    assert result["bottleneck_node_code"] == "IRON"
    assert result["effective_capacity_pph"] == 800
    assert result["throughput_pph"] == 800 and result["shortfall_pph"] == 100
    assert result["utilisation_bps"] == 11_250 and result["has_shortfall"] is True
    ranked = result["ranked"]
    assert isinstance(ranked, list)
    assert [
        (row["node_code"], row["capacity_pph"], row["utilisation_bps"], row["headroom_pph"])
        for row in ranked
    ] == [
        ("IRON", 800, 11_250, -100),
        ("DRY", 1000, 9_000, 100),
        ("WASH", 1200, 7_500, 300),
        ("PACK", 1500, 6_000, 600),
        ("SORT", 2000, 4_500, 1100),
    ]
    calm = smartplant_twin_flow.bottleneck_analysis(db, "NORTH", 700)
    assert calm["throughput_pph"] == 700 and calm["has_shortfall"] is False
    assert calm["utilisation_bps"] == 8_750


def test_snapshot_freezes_state_and_queues(db: Database) -> None:
    twin(db)
    snapshot = smartplant_twin_flow.take_snapshot(
        db, ACTOR, "SNAP-1", "NORTH", "2027-03-01T08:00:00", 900, queues={"WASH": 240, "IRON": 400}
    )
    assert snapshot["bottleneck_node_code"] == "IRON"
    assert snapshot["effective_capacity_pph"] == 800
    assert snapshot["throughput_pph"] == 800 and snapshot["shortfall_pph"] == 100
    assert snapshot["wip_pieces"] == 640
    # Waits: WASH ceil(240*60/1200)=12, IRON ceil(400*60/800)=30;
    # transfers 10+5+15+5=35; lead time 77 minutes exactly.
    assert snapshot["lead_time_minutes"] == 77
    assert snapshot["has_shortfall"] is True
    lines = snapshot["lines"]
    assert isinstance(lines, list)
    by_code = {row["node_code"]: row for row in lines}
    assert by_code["WASH"]["wait_minutes"] == 12
    assert by_code["IRON"]["wait_minutes"] == 30
    assert by_code["IRON"]["utilisation_bps"] == 11_250
    shown = smartplant_twin_flow.get_snapshot(db, "SNAP-1")
    assert shown["wip_pieces"] == 640 and len(shown["lines"]) == 5
    with pytest.raises(ValidationError, match="unknown twin node"):
        smartplant_twin_flow.take_snapshot(
            db, ACTOR, "SNAP-2", "NORTH", "2027-03-01T09:00:00", 900, queues={"NOPE": 10}
        )


def test_offline_node_leaves_the_chain(db: Database) -> None:
    twin(db)
    smartplant_twin.set_node_status(db, ACTOR, "IRON", "offline")
    result = smartplant_twin_flow.bottleneck_analysis(db, "NORTH", 900)
    assert result["bottleneck_node_code"] == "DRY"
    assert result["effective_capacity_pph"] == 1000
    assert result["shortfall_pph"] == 0
    ranked = result["ranked"]
    assert isinstance(ranked, list) and len(ranked) == 4


def test_what_if_add_machine_and_rate(db: Database) -> None:
    twin(db)
    result = smartplant_twin_flow.what_if(db, "NORTH", 900, add_machines={"IRON": 1})
    assert result["before"]["bottleneck_node_code"] == "IRON"
    assert result["before"]["effective_capacity_pph"] == 800
    assert result["after"]["bottleneck_node_code"] == "DRY"
    assert result["after"]["effective_capacity_pph"] == 1000
    assert result["after"]["throughput_pph"] == 900
    assert result["capacity_delta_pph"] == 200
    assert result["throughput_delta_pph"] == 100
    assert result["still_short"] is False
    # +25% ironer rate: 400*1.25=500 per machine, 1000 total; DRY ties
    # at 1000 and wins the bottleneck on lower sequence.
    rated = smartplant_twin_flow.what_if(db, "NORTH", 900, rate_bps={"IRON": 12_500})
    assert rated["after"]["effective_capacity_pph"] == 1000
    assert rated["after"]["bottleneck_node_code"] == "DRY"
    # What-if writes nothing.
    node = smartplant_twin.get_node(db, "IRON")
    assert node["machines_count"] == 2 and node["rate_pieces_per_hour"] == 400
    with pytest.raises(ValidationError, match="unknown/offline"):
        smartplant_twin_flow.what_if(db, "NORTH", 900, add_machines={"NOPE": 1})
    with pytest.raises(ValidationError, match="would leave IRON with 0"):
        smartplant_twin_flow.what_if(db, "NORTH", 900, add_machines={"IRON": -2})
    # Demand beyond even the improved plant stays short.
    short = smartplant_twin_flow.what_if(db, "NORTH", 5000, add_machines={"IRON": 1})
    assert short["still_short"] is True
    assert short["after"]["shortfall_pph"] == 4000
