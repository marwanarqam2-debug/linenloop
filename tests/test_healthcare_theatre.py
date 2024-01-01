"""Pack recalls and theatre procedures, cases and consumption."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from healthcare_seed import (
    make_pack_type,
    make_procedure,
    make_sterile_packs,
    seed_hospital,
)
from linenloop import (
    case_allocation,
    pack_recall_decisions,
    pack_recalls,
    sterile_packs,
    theatre_cases,
    theatre_procedures,
    theatre_scheduling,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _seed_theatre(db: Database, packs: int = 4) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_sterile_packs(db, [f"SP-{n}" for n in range(1, packs + 1)])
    make_procedure(db)


def _schedule(
    db: Database, code: str = "CASE-1", at: str = "2027-02-10T09:00", theatre: str = "T1"
) -> None:
    theatre_scheduling.schedule_case(
        db,
        ACTOR,
        code,
        "HOSP-1",
        "main",
        "PROC-ORTHO",
        at,
        theatre,
        f"REF-{code}",
    )


def test_procedure_pack_list_costs(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_pack_type(db, code="PACK-SHEET", price_cents=1200)
    procedure = make_procedure(db, lines=(("PACK-GOWN", 2, True), ("PACK-SHEET", 1, False)))
    assert procedure["mandatory_packs"] == 2
    assert procedure["mandatory_cost_cents"] == 5000
    assert procedure["optional_cost_cents"] == 1200
    with pytest.raises(StateError):
        theatre_procedures.set_procedure_pack_line(db, ACTOR, "PROC-ORTHO", "PACK-GOWN", 3)


def test_case_allocation_fefo_and_consumption(db: Database) -> None:
    _seed_theatre(db)
    # A second, later-expiring batch: FEFO must take SP-1/SP-2 first.
    make_sterile_packs(db, ["SP-9"], cycle="CYC-2", finished_at="2027-01-20T09:00")
    _schedule(db)
    case = case_allocation.allocate_case_packs(db, ACTOR, "CASE-1", "2027-02-09T09:00")
    assert case["allocated_packs"] == 2
    allocations = theatre_scheduling.list_case_allocations(db, "CASE-1")
    assert [row["pack_code"] for row in allocations] == ["SP-1", "SP-2"]
    with pytest.raises(StateError, match="full pack list"):
        case_allocation.allocate_case_packs(db, ACTOR, "CASE-1", "2027-02-09T10:00")
    case_allocation.prepare_case(db, ACTOR, "CASE-1", "2027-02-10T08:00")
    started = theatre_cases.start_case(db, ACTOR, "CASE-1", "2027-02-10T09:05")
    assert started["status"] == "in_progress"
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "issued"
    theatre_cases.open_case_pack(db, ACTOR, "CASE-1", "SP-1", "2027-02-10T09:20")
    completed = theatre_cases.complete_case(
        db,
        ACTOR,
        "CASE-1",
        "2027-02-10T10:35",
        unopened_disposition="sterile",
        wasted_pack_codes=[],
    )
    assert completed["status"] == "completed"
    assert completed["actual_minutes"] == 90
    assert completed["consumed_cents"] == 2500
    assert completed["waste_cents"] == 0
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "opened"
    assert sterile_packs.get_pack(db, "SP-2")["status"] == "sterile"
    summary = theatre_cases.case_consumption(db, "2027-02-01", "2027-02-28")
    assert summary["cases"] == 1
    assert summary["consumed_cents"] == 2500
    assert summary["average_consumed_cents"] == 2500


def test_case_waste_and_soiled_return(db: Database) -> None:
    _seed_theatre(db)
    _schedule(db)
    case_allocation.allocate_case_packs(db, ACTOR, "CASE-1", "2027-02-09T09:00")
    theatre_cases.start_case(db, ACTOR, "CASE-1", "2027-02-10T09:00")
    theatre_cases.open_case_pack(db, ACTOR, "CASE-1", "SP-1", "2027-02-10T09:10")
    theatre_cases.open_case_pack(db, ACTOR, "CASE-1", "SP-2", "2027-02-10T09:15")
    with pytest.raises(ConflictError, match="not opened"):
        theatre_cases.complete_case(
            db, ACTOR, "CASE-1", "2027-02-10T10:00", wasted_pack_codes=["SP-3"]
        )
    completed = theatre_cases.complete_case(
        db,
        ACTOR,
        "CASE-1",
        "2027-02-10T10:30",
        unopened_disposition="soiled",
        wasted_pack_codes=["SP-2"],
    )
    assert completed["consumed_cents"] == 5000
    assert completed["waste_cents"] == 2500


def test_case_slot_conflicts_and_reschedule(db: Database) -> None:
    _seed_theatre(db)
    _schedule(db, code="CASE-1", at="2027-02-10T09:00")
    # 90 minutes + 30 turnover occupies T1 until 11:00.
    with pytest.raises(ConflictError, match="CASE-1"):
        _schedule(db, code="CASE-2", at="2027-02-10T10:30")
    _schedule(db, code="CASE-2", at="2027-02-10T11:00")
    _schedule(db, code="CASE-3", at="2027-02-10T10:30", theatre="T2")
    case_allocation.allocate_case_packs(db, ACTOR, "CASE-1", "2027-02-09T09:00")
    # Packs expire 2027-04-02; moving past expiry is refused.
    with pytest.raises(ConflictError, match="expires"):
        theatre_scheduling.reschedule_case(db, ACTOR, "CASE-1", "2027-04-05T09:00", "list moved")
    moved = theatre_scheduling.reschedule_case(
        db, ACTOR, "CASE-1", "2027-02-12T09:00", "list moved"
    )
    assert moved["scheduled_at"] == "2027-02-12T09:00"
    cancelled = theatre_scheduling.cancel_case(
        db, ACTOR, "CASE-1", "patient unfit", "2027-02-11T09:00"
    )
    assert cancelled["status"] == "cancelled"
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "sterile"
    assert sterile_packs.get_pack(db, "SP-1")["holder_customer_code"] is None


def test_case_allocation_shortfall_is_atomic(db: Database) -> None:
    _seed_theatre(db, packs=1)  # procedure needs 2
    _schedule(db)
    with pytest.raises(ConflictError, match="needs 2, 1 sterile"):
        case_allocation.allocate_case_packs(db, ACTOR, "CASE-1", "2027-02-09T09:00")
    assert theatre_scheduling.list_case_allocations(db, "CASE-1") == []
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "sterile"
    with pytest.raises(ConflictError, match="short of mandatory"):
        theatre_cases.start_case(db, ACTOR, "CASE-1", "2027-02-10T09:00")


def test_case_manual_reserve_and_release(db: Database) -> None:
    _seed_theatre(db)
    make_pack_type(db, code="PACK-SHEET", price_cents=1200)
    make_sterile_packs(db, ["SP-S1"], pack_type="PACK-SHEET", cycle="CYC-9")
    _schedule(db)
    with pytest.raises(ConflictError, match="not on procedure"):
        case_allocation.reserve_case_pack(db, ACTOR, "CASE-1", "SP-S1", "2027-02-09T09:00")
    case_allocation.reserve_case_pack(db, ACTOR, "CASE-1", "SP-3", "2027-02-09T09:00")
    case_allocation.reserve_case_pack(db, ACTOR, "CASE-1", "SP-4", "2027-02-09T09:05")
    with pytest.raises(ConflictError, match="already holds"):
        case_allocation.reserve_case_pack(db, ACTOR, "CASE-1", "SP-1", "2027-02-09T09:10")
    case_allocation.prepare_case(db, ACTOR, "CASE-1", "2027-02-09T12:00")
    case_allocation.release_case_pack(
        db, ACTOR, "CASE-1", "SP-4", "2027-02-09T13:00", reason="damaged wrap"
    )
    assert theatre_scheduling.get_case(db, "CASE-1")["status"] == "scheduled"
    assert sterile_packs.get_pack(db, "SP-4")["status"] == "sterile"


def test_recall_lifecycle(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_sterile_packs(db, ["SP-1", "SP-2", "SP-3"])
    sterile_packs.issue_pack(db, ACTOR, "SP-2", "HOSP-1", "2027-01-10T09:00", site_code="main")
    sterile_packs.issue_pack(db, ACTOR, "SP-3", "HOSP-1", "2027-01-10T09:00", site_code="main")
    sterile_packs.open_pack(db, ACTOR, "SP-3", "2027-01-10T11:00")
    with pytest.raises(ValidationError, match="scope"):
        pack_recalls.initiate_recall(db, ACTOR, "REC-X", "suspect", "high", "2027-01-12T09:00")
    recall = pack_recalls.initiate_recall(
        db,
        ACTOR,
        "REC-1",
        "indicator failure",
        "high",
        "2027-01-12T09:00",
        cycle_code="CYC-1",
    )
    assert recall["line_count"] == 3
    assert recall["value_at_risk_cents"] == 7500
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "recalled"
    assert sterile_packs.get_pack(db, "SP-3")["status"] == "opened"
    with pytest.raises(ConflictError, match="undecided"):
        pack_recall_decisions.close_recall(db, ACTOR, "REC-1", "2027-01-13T09:00")
    with pytest.raises(ConflictError, match="at customers"):
        pack_recall_decisions.contain_recall(db, ACTOR, "REC-1", "2027-01-13T09:00")
    pack_recall_decisions.record_recall_disposition(
        db, ACTOR, "REC-1", "SP-2", "returned", "2027-01-13T10:00"
    )
    assert sterile_packs.get_pack(db, "SP-2")["status"] == "quarantined"
    pack_recall_decisions.record_recall_disposition(
        db,
        ACTOR,
        "REC-1",
        "SP-3",
        "confirmed_used",
        "2027-01-13T11:00",
        note="hospital notified",
    )
    contained = pack_recall_decisions.contain_recall(db, ACTOR, "REC-1", "2027-01-13T12:00")
    assert contained["status"] == "contained"
    pack_recall_decisions.record_recall_disposition(
        db, ACTOR, "REC-1", "SP-1", "destroyed", "2027-01-14T09:00"
    )
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "retired"
    # High severity: initiator cannot close.
    with pytest.raises(ConflictError, match="initiator"):
        pack_recall_decisions.close_recall(db, ACTOR, "REC-1", "2027-01-14T10:00")
    closed = pack_recall_decisions.close_recall(db, "pat", "REC-1", "2027-01-14T10:00")
    assert closed["status"] == "closed"
    assert closed["value_at_risk_cents"] == 0


def test_recall_empty_scope_and_not_found(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_sterile_packs(db, ["SP-1"])
    with pytest.raises(ConflictError, match="no sterilised packs"):
        pack_recalls.initiate_recall(
            db,
            ACTOR,
            "REC-1",
            "suspect",
            "low",
            "2027-01-12T09:00",
            sterilised_from="2027-03-01",
            sterilised_to="2027-03-31",
        )
    pack_recalls.initiate_recall(
        db,
        ACTOR,
        "REC-1",
        "suspect",
        "low",
        "2027-01-12T09:00",
        pack_type_code="PACK-GOWN",
    )
    pack_recall_decisions.record_recall_disposition(
        db, ACTOR, "REC-1", "SP-1", "not_found", "2027-01-13T09:00"
    )
    with pytest.raises(ConflictError, match="undecided"):
        pack_recall_decisions.close_recall(db, ACTOR, "REC-1", "2027-01-14T09:00")
    with pytest.raises(ValidationError, match="note"):
        pack_recall_decisions.record_recall_disposition(
            db, ACTOR, "REC-1", "SP-1", "waived", "2027-01-14T09:00"
        )
    pack_recall_decisions.record_recall_disposition(
        db,
        ACTOR,
        "REC-1",
        "SP-1",
        "waived",
        "2027-01-14T09:00",
        note="written off after search",
    )
    assert (
        pack_recall_decisions.close_recall(db, ACTOR, "REC-1", "2027-01-15T09:00")["status"]
        == "closed"
    )
