"""OEE loss tree, events, runs and period reports."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_machine, make_plant
from linenloop import oee_events, oee_losses, oee_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maintenance import record_downtime


def seed(db: Database) -> None:
    make_plant(db)
    make_machine(db, code="W-1", programs="standard")
    oee_losses.seed_loss_categories(db, ACTOR)


def seed_shift(db: Database) -> None:
    """480-minute shift: 30 planned, 45 breakdown, 700 pieces, 665 good."""
    seed(db)
    oee_events.record_event(
        db, ACTOR, "E1", "W-1", "changeover", "2027-01-04T06:00", "2027-01-04T06:30"
    )
    oee_events.record_event(
        db,
        ACTOR,
        "E2",
        "W-1",
        "breakdown_mechanical",
        "2027-01-04T08:00",
        "2027-01-04T08:45",
    )
    oee_reports.create_run(
        db,
        ACTOR,
        "OEE-1",
        "W-1",
        "2027-01-04T06:00",
        "2027-01-04T14:00",
        ideal_cycle_milli_minutes=500,
        total_pieces=700,
        good_pieces=665,
        rewash_pieces=28,
        reject_pieces=7,
    )


def test_seed_categories_idempotent(db: Database) -> None:
    make_plant(db)
    first = oee_losses.seed_loss_categories(db, ACTOR)
    assert len(first["created"]) == 16
    second = oee_losses.seed_loss_categories(db, ACTOR)
    assert second["created"] == []
    assert len(second["skipped"]) == 16
    tree = oee_losses.category_tree(db)
    paths = {row["code"]: row["path"] for row in tree}
    assert paths["breakdown_mechanical"] == ("availability_loss/breakdown/breakdown_mechanical")


def test_category_parent_rules(db: Database) -> None:
    seed(db)
    with pytest.raises(ConflictError, match="disagrees with parent"):
        oee_losses.add_loss_category(
            db, ACTOR, "odd", "Odd", "availability", parent_code="planned_stop"
        )
    row = oee_losses.add_loss_category(
        db,
        ACTOR,
        "steam_loss",
        "Steam supply",
        "availability",
        parent_code="availability_loss",
    )
    assert row["is_planned"] == 0
    planned = oee_losses.add_loss_category(db, ACTOR, "deep_clean", "Deep clean", "planned")
    assert planned["is_planned"] == 1


def test_event_overlap_refused_and_close(db: Database) -> None:
    seed(db)
    oee_events.record_event(
        db, ACTOR, "E1", "W-1", "breakdown", "2027-01-04T08:00", "2027-01-04T08:45"
    )
    with pytest.raises(ConflictError, match="already has OEE event"):
        oee_events.record_event(
            db, ACTOR, "E2", "W-1", "minor_stop", "2027-01-04T08:30", "2027-01-04T09:00"
        )
    oee_events.record_event(db, ACTOR, "E3", "W-1", "waiting_linen", "2027-01-04T10:00")
    assert len(oee_events.list_events(db, open_only=True)) == 1
    closed = oee_events.close_event(db, ACTOR, "E3", "2027-01-04T10:20")
    assert closed["minutes"] == 20
    with pytest.raises(StateError, match="already closed"):
        oee_events.close_event(db, ACTOR, "E3", "2027-01-04T10:30")


def test_compute_run_exact_oee(db: Database) -> None:
    seed_shift(db)
    result = oee_reports.compute_run(db, "OEE-1")
    assert result["planned_minutes"] == 480
    assert result["planned_stop_minutes"] == 30
    assert result["planned_production_minutes"] == 450
    assert result["operating_minutes"] == 405
    assert result["availability_bps"] == 9000
    assert result["performance_bps"] == 8642
    assert result["quality_bps"] == 9500
    assert result["oee_bps"] == 7389
    # Exact reconciliation in milli-minutes.
    losses = (
        result["valuable_milli_minutes"]
        + result["availability_loss_milli_minutes"]
        + result["performance_loss_milli_minutes"]
        + result["quality_loss_milli_minutes"]
    )
    assert losses == 450 * 1000


def test_compute_pareto_excludes_planned_stops(db: Database) -> None:
    seed_shift(db)
    losses = oee_reports.compute_run(db, "OEE-1")["losses"]
    codes = [row["category_code"] for row in losses]
    assert "changeover" not in codes
    assert codes == ["performance_loss", "breakdown_mechanical", "quality_loss"]
    assert losses[0]["milli_minutes"] == 55000
    assert losses[-1]["cumulative_bps"] == 10000
    shares = [row["share_bps"] for row in losses]
    assert shares == sorted(shares, reverse=True)


def test_performance_over_ideal_flagged_and_capped(db: Database) -> None:
    seed(db)
    oee_reports.create_run(
        db,
        ACTOR,
        "OEE-1",
        "W-1",
        "2027-01-04T06:00",
        "2027-01-04T07:00",
        ideal_cycle_milli_minutes=500,
        total_pieces=200,
        good_pieces=200,
    )
    result = oee_reports.compute_run(db, "OEE-1")
    assert result["performance_bps"] == 16667
    assert result["performance_over_ideal"] is True
    assert result["performance_capped_bps"] == 10000
    assert result["oee_bps"] == 10000


def test_run_piece_counts_validated(db: Database) -> None:
    seed(db)
    with pytest.raises(ValidationError, match="cannot exceed total"):
        oee_reports.create_run(
            db,
            ACTOR,
            "OEE-1",
            "W-1",
            "2027-01-04T06:00",
            "2027-01-04T14:00",
            ideal_cycle_milli_minutes=500,
            total_pieces=100,
            good_pieces=90,
            rewash_pieces=20,
        )


def test_finalise_run_freezes_figures(db: Database) -> None:
    seed_shift(db)
    result = oee_reports.finalise_run(db, ACTOR, "OEE-1")
    assert result["status"] == "finalised"
    stored = oee_reports.get_run(db, "OEE-1")
    assert stored["oee_bps"] == 7389
    assert stored["availability_bps"] == 9000
    with pytest.raises(StateError, match="already finalised"):
        oee_reports.finalise_run(db, ACTOR, "OEE-1")


def test_loss_tree_rollup_reconciles(db: Database) -> None:
    seed_shift(db)
    rows = oee_losses.loss_tree_report(db, "2027-01-04", "2027-01-04")
    by_code = {row["category_code"]: row for row in rows}
    assert by_code["breakdown_mechanical"]["own_minutes"] == 45
    assert by_code["breakdown"]["total_minutes"] == 45
    assert by_code["availability_loss"]["total_minutes"] == 45
    assert by_code["planned_stop"]["total_minutes"] == 30
    assert by_code["changeover"]["own_minutes"] == 30


def test_period_pareto_and_report(db: Database) -> None:
    seed_shift(db)
    pareto = oee_reports.period_pareto(db, "2027-01-04", "2027-01-04", plant_code="NORTH")
    assert pareto[0]["category_code"] == "performance_loss"
    assert pareto[-1]["cumulative_bps"] == 10000
    report = oee_reports.period_report(db, "2027-01-04", "2027-01-04", plant_code="NORTH")
    assert report["worst_machine"] == "W-1"
    assert report["machines"][0]["oee_bps"] == 7389
    assert report["total"] is not None
    assert report["total"]["oee_bps"] == 7389
    empty = oee_reports.period_report(db, "2027-02-01", "2027-02-02")
    assert empty["machines"] == []
    assert empty["total"] is None


def test_maintenance_downtime_folded_in_on_request(db: Database) -> None:
    seed(db)
    record_downtime(db, ACTOR, "W-1", "breakdown", "2027-01-04T08:00", "2027-01-04T09:00")
    oee_reports.create_run(
        db,
        ACTOR,
        "OEE-1",
        "W-1",
        "2027-01-04T06:00",
        "2027-01-04T14:00",
        ideal_cycle_milli_minutes=500,
        total_pieces=700,
        good_pieces=665,
    )
    without = oee_reports.compute_run(db, "OEE-1")
    assert without["unplanned_stop_minutes"] == 0
    with_maintenance = oee_reports.compute_run(db, "OEE-1", include_maintenance=True)
    assert with_maintenance["unplanned_stop_minutes"] == 60
    assert with_maintenance["availability_bps"] == 8750
    tree = oee_losses.loss_tree_report(db, "2027-01-04", "2027-01-04", include_maintenance=True)
    assert any(row["category_code"] == "maintenance:breakdown" for row in tree)


def test_open_event_counts_to_window_end(db: Database) -> None:
    seed(db)
    oee_events.record_event(db, ACTOR, "E1", "W-1", "breakdown", "2027-01-04T13:30")
    oee_reports.create_run(
        db,
        ACTOR,
        "OEE-1",
        "W-1",
        "2027-01-04T06:00",
        "2027-01-04T14:00",
        ideal_cycle_milli_minutes=500,
        total_pieces=100,
        good_pieces=100,
    )
    result = oee_reports.compute_run(db, "OEE-1")
    assert result["unplanned_stop_minutes"] == 30
    assert result["open_events"] == 1


def test_event_clipped_to_run_window(db: Database) -> None:
    seed(db)
    oee_events.record_event(
        db, ACTOR, "E1", "W-1", "breakdown", "2027-01-04T05:00", "2027-01-04T06:30"
    )
    oee_reports.create_run(
        db,
        ACTOR,
        "OEE-1",
        "W-1",
        "2027-01-04T06:00",
        "2027-01-04T14:00",
        ideal_cycle_milli_minutes=500,
        total_pieces=100,
        good_pieces=100,
    )
    assert oee_reports.compute_run(db, "OEE-1")["unplanned_stop_minutes"] == 30
