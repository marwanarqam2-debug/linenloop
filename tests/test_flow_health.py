"""Flow health checks, export spec coverage and audit trail."""

from __future__ import annotations

from conftest import ACTOR, table_names
from flow_seed import NETWORK, PROFILE, SECOND, adopted_plan, flow_world
from linenloop import flow_bottlenecks, flow_dbr, flow_scenarios, flow_throughput, flow_toc
from linenloop.db import Database
from linenloop.export_spec import TABLES
from linenloop.export_spec_flow import TABLES as FLOW_TABLES
from linenloop.health_flow import flow_checks


def _statuses(db: Database) -> dict[str, str]:
    return {check["name"]: check["status"] for check in flow_checks(db, table_names(db))}


def test_healthy_world_passes_flow_checks(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    flow_bottlenecks.analyse_bottleneck(db, ACTOR, "BN-1", NETWORK, PROFILE, "2027-02-24")
    flow_dbr.add_policy(db, ACTOR, "DBR-1", NETWORK, "SOUTH", 120, 60, 60)
    flow_throughput.add_period(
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
    flow_throughput.finalise_period(db, SECOND, "TP-W10", "2027-03-08")
    flow_scenarios.add_scenario(
        db,
        ACTOR,
        "SC-UP",
        NETWORK,
        PROFILE,
        "Double EAST",
        "capacity_uplift",
        delta_bps=10000,
        target_node="EAST",
    )
    flow_scenarios.evaluate_scenario(db, ACTOR, "SC-UP", "2027-02-24")
    flow_scenarios.decide_scenario(db, SECOND, "SC-UP", "adopt", "2027-02-25", plan_code="PLAN-UP")
    statuses = _statuses(db)
    failures = [name for name, status in statuses.items() if status == "fail"]
    assert failures == []
    assert statuses["flow_plan_totals"] == "ok"
    assert statuses["flow_allocation_capacity"] == "ok"
    assert statuses["flow_throughput_arithmetic"] == "ok"


def test_health_catches_corrupted_plan_totals(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    # Raw corruption the domain refuses to write: health must catch it.
    db.execute("UPDATE flow_plans SET total_allocated_grams = 1 WHERE code = 'PLAN-1'")
    statuses = _statuses(db)
    assert statuses["flow_plan_totals"] == "fail"


def test_health_catches_over_capacity_allocation(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    db.execute(
        "UPDATE flow_allocations SET allocated_grams = capacity_grams + 1"
        " WHERE serving_node_id = (SELECT id FROM flow_nodes WHERE code = 'EAST')"
        " AND source_node_id = serving_node_id"
    )
    statuses = _statuses(db)
    assert statuses["flow_allocation_capacity"] == "fail"


def test_health_warns_on_drafts_and_open_cycles(db: Database) -> None:
    flow_world(db)
    flow_toc.add_cycle(db, ACTOR, "TOC-1", NETWORK, "Relieve SOUTH", "SOUTH", "OPS", "2027-03-01")
    statuses = _statuses(db)
    assert statuses["flow_toc_cycles_open"] == "warn"
    assert statuses["flow_plans_draft"] == "ok"


def test_export_spec_covers_every_flow_table_and_column(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    tables = table_names(db)
    for table, columns in FLOW_TABLES.items():
        assert table in tables
        assert TABLES[table] == columns
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table


def test_mutations_are_audited_with_actor(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'flow%'")
    }
    assert "flow_network.create" in actions
    assert "flow_node.create" in actions
    assert "flow_plan.create" in actions
    assert "flow_plan.status" in actions
    actors = {
        str(row["actor"])
        for row in db.query("SELECT actor FROM audit_log WHERE entity LIKE 'flow%'")
    }
    assert actors <= {ACTOR, SECOND}
    assert SECOND in actors
