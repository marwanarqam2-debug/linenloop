"""Release gate and segregation of duties: the second-person rule."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import (
    pharma_batches,
    pharma_dose,
    pharma_oos,
    pharma_programmes,
    pharma_quality,
    pharma_release,
    pharma_reports,
    pharma_tests,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from pharma_seed import (
    PROCESSOR,
    QA,
    RELEASER,
    SUBMITTER,
    passing_tests,
    pharma_world,
    processed_batch,
    releasable_batch,
)


def test_happy_path_release_and_expiry(db: Database) -> None:
    pharma_world(db)
    releasable_batch(db, quantity=100)
    batch = pharma_batches.get_batch(db, "BAT-1")
    assert batch["status"] == "quarantine"
    assert batch["total_cents"] == 100 * 4500
    assert batch["dosimeter_count"] == 3
    assert batch["dose_min_deci_kgy"] == 260
    assert batch["dose_max_deci_kgy"] == 340
    assert batch["dose_mean_deci_kgy"] == 300
    gates = pharma_release.release_gates(db, batch)
    assert gates["ready"] is True
    released = pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-05")
    assert released["status"] == "released"
    assert released["released_by"] == RELEASER
    # Processed 2027-02-02 plus the 180-day shelf life.
    assert released["sterile_expiry_on"] == "2027-08-01"
    with pytest.raises(ConflictError):
        pharma_release.release_batch(db, QA, "BAT-1", "2027-02-06")


def test_processor_and_submitter_cannot_release(db: Database) -> None:
    pharma_world(db)
    releasable_batch(db)
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_release.release_batch(db, PROCESSOR, "BAT-1", "2027-02-05")
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_release.release_batch(db, SUBMITTER, "BAT-1", "2027-02-05")
    # Case does not launder identity.
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_release.release_batch(db, "Processor", "BAT-1", "2027-02-05")
    assert pharma_batches.get_batch(db, "BAT-1")["status"] == "quarantine"


def test_release_blocked_without_required_tests(db: Database) -> None:
    pharma_world(db)
    processed_batch(db)
    pharma_batches.submit_batch(db, SUBMITTER, "BAT-1", "2027-02-04")
    gates = pharma_release.release_gates(db, pharma_batches.get_batch(db, "BAT-1"))
    assert gates["ready"] is False
    blockers = gates["blockers"]
    assert isinstance(blockers, list)
    assert any("bioburden" in str(b) for b in blockers)
    assert any("endotoxin" in str(b) for b in blockers)
    with pytest.raises(ConflictError, match="not releasable"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-05")


def test_failing_result_oos_and_invalidation_path(db: Database) -> None:
    pharma_world(db)
    processed_batch(db)
    failing = pharma_tests.record_test(
        db,
        ACTOR,
        "T-BIO",
        "BAT-1",
        "bioburden",
        "SMP-01",
        140,
        100,
        "2027-02-03",
        "LAB-01",
    )
    assert failing["outcome"] == "fail"
    assert failing["alert"] == 1
    pharma_tests.record_test(
        db,
        ACTOR,
        "T-END",
        "BAT-1",
        "endotoxin",
        "SMP-02",
        120,
        250,
        "2027-02-03",
        "LAB-01",
    )
    pharma_batches.submit_batch(db, SUBMITTER, "BAT-1", "2027-02-04")
    with pytest.raises(ConflictError, match="failing result"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-05")
    pharma_oos.open_oos(db, ACTOR, "OOS-1", "T-BIO", "2027-02-04")
    with pytest.raises(ConflictError, match="open out-of-spec"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-05")
    # The opener cannot close their own investigation.
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_oos.close_oos(
            db,
            ACTOR,
            "OOS-1",
            "2027-02-05",
            "closed_invalidated",
            "lab_error",
            "Incubator fault; result invalid",
        )
    # Invalidation needs a laboratory error, not a process cause.
    with pytest.raises(ConflictError, match="laboratory error"):
        pharma_oos.close_oos(
            db,
            QA,
            "OOS-1",
            "2027-02-05",
            "closed_invalidated",
            "process",
            "Process drift",
        )
    pharma_oos.close_oos(
        db,
        QA,
        "OOS-1",
        "2027-02-05",
        "closed_invalidated",
        "lab_error",
        "Incubator fault; result invalid",
    )
    assert pharma_tests.get_test(db, "T-BIO")["status"] == "invalidated"
    # Still blocked: no passing bioburden on record yet.
    with pytest.raises(ConflictError, match="no passing bioburden"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-06")
    pharma_tests.record_test(
        db,
        ACTOR,
        "T-BIO2",
        "BAT-1",
        "bioburden",
        "SMP-03",
        30,
        100,
        "2027-02-06",
        "LAB-01",
    )
    released = pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-07")
    assert released["status"] == "released"


def test_confirmed_oos_keeps_batch_blocked(db: Database) -> None:
    pharma_world(db)
    processed_batch(db)
    pharma_tests.record_test(
        db,
        ACTOR,
        "T-BIO",
        "BAT-1",
        "bioburden",
        "SMP-01",
        140,
        100,
        "2027-02-03",
        "LAB-01",
    )
    passing = pharma_tests.record_test(
        db,
        ACTOR,
        "T-END",
        "BAT-1",
        "endotoxin",
        "SMP-02",
        90,
        100,
        "2027-02-03",
        "LAB-01",
    )
    # 90 of a 100 limit passes but crosses the 80% alert share.
    assert passing["outcome"] == "pass"
    assert passing["alert"] == 1
    pharma_batches.submit_batch(db, SUBMITTER, "BAT-1", "2027-02-04")
    pharma_oos.open_oos(db, ACTOR, "OOS-1", "T-BIO", "2027-02-04")
    pharma_oos.close_oos(
        db,
        QA,
        "OOS-1",
        "2027-02-05",
        "closed_confirmed",
        "process",
        "Bioburden excursion confirmed; reject batch",
    )
    with pytest.raises(ConflictError, match="failing result"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-06")
    rejected = pharma_release.reject_batch(
        db, RELEASER, "BAT-1", "2027-02-06", "Confirmed bioburden excursion"
    )
    assert rejected["status"] == "rejected"
    assert rejected["reject_reason"] == "Confirmed bioburden excursion"


def test_dose_window_and_dosimeter_count_gates(db: Database) -> None:
    pharma_world(db)
    pharma_batches.plan_batch(db, ACTOR, "BAT-9", "PRG-B", "e_beam", 10, 250, 400, "2027-02-01")
    pharma_batches.process_batch(db, PROCESSOR, "BAT-9", "2027-02-02")
    pharma_dose.record_dose(db, PROCESSOR, "BAT-9", "DOS-1", "front", 260)
    with pytest.raises(ConflictError, match="dosimeter reading"):
        pharma_batches.submit_batch(db, SUBMITTER, "BAT-9", "2027-02-03")
    pharma_dose.record_dose(db, PROCESSOR, "BAT-9", "DOS-2", "middle", 240)
    pharma_dose.record_dose(db, PROCESSOR, "BAT-9", "DOS-3", "back", 300)
    with pytest.raises(ConflictError, match="outside its window"):
        pharma_batches.submit_batch(db, SUBMITTER, "BAT-9", "2027-02-03")
    with pytest.raises(ConflictError, match="already has a reading"):
        pharma_dose.record_dose(db, PROCESSOR, "BAT-9", "DOS-1", "front", 270)
    with pytest.raises(ValidationError, match="dose window"):
        pharma_batches.plan_batch(db, ACTOR, "BAT-10", "PRG-B", "gamma", 10, 400, 250, "2027-02-01")


def test_major_deviation_and_suspended_programme_block(db: Database) -> None:
    pharma_world(db)
    releasable_batch(db)
    pharma_quality.open_deviation(
        db,
        ACTOR,
        "DEV-1",
        "batch",
        "major",
        "Load pattern changed",
        "2027-02-04",
        batch_code="BAT-1",
    )
    with pytest.raises(ConflictError, match="major/critical deviation"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-05")
    pharma_quality.add_capa(db, ACTOR, "CAPA-1", "Re-map load", "OWN-01", "2027-03-01")
    pharma_quality.close_deviation(db, QA, "DEV-1", "2027-02-05", capa_code="CAPA-1")
    pharma_programmes.set_programme_status(db, ACTOR, "PRG-B", "suspended")
    with pytest.raises(ConflictError, match="programme is suspended"):
        pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-06")
    pharma_programmes.set_programme_status(db, ACTOR, "PRG-B", "active")
    assert pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-06")["status"] == "released"


def test_reject_needs_second_person_and_reason(db: Database) -> None:
    pharma_world(db)
    processed_batch(db)
    passing_tests(db)
    pharma_batches.submit_batch(db, SUBMITTER, "BAT-1", "2027-02-04")
    with pytest.raises(ConflictError, match="segregation of duties"):
        pharma_release.reject_batch(db, PROCESSOR, "BAT-1", "2027-02-05", "Suspect load")
    with pytest.raises(ValidationError, match="reject reason"):
        pharma_release.reject_batch(db, RELEASER, "BAT-1", "2027-02-05", "  ")


def test_batch_audit_trail_covers_evidence_chain(db: Database) -> None:
    pharma_world(db)
    releasable_batch(db)
    pharma_release.release_batch(db, RELEASER, "BAT-1", "2027-02-05")
    trail = pharma_reports.batch_audit_trail(db, "BAT-1")
    actions = [str(row["action"]) for row in trail]
    assert "pharma_batch.create" in actions
    assert actions.count("pharma_batch.dose") == 3
    assert "pharma_test_result.create" in actions
    assert actions[-1] == "pharma_batch.status"
    actors = {str(row["actor"]) for row in trail}
    assert {PROCESSOR, SUBMITTER, RELEASER} <= actors
    assert all(str(row["actor"]).strip() for row in trail)
