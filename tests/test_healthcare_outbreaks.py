"""Outbreak declaration, response, quarantine, clearance, reports."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from healthcare_seed import (
    make_contract,
    make_delivery,
    make_pack_type,
    make_procedure,
    make_protocol,
    make_sterile_packs,
    seed_hospital,
)
from linenloop import (
    healthcare_reports,
    outbreak_clearance,
    outbreak_response,
    outbreak_stock,
    outbreaks,
    protocol_compliance,
    sterile_packs,
    theatre_scheduling,
    ward_protocols,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.health import health_report
from linenloop.inventory import move_stock, pool_balance, receive_stock


def _seed_outbreak(db: Database, severity: str = "high") -> None:
    seed_hospital(db)
    make_protocol(db)  # standard PROTO-ICU active
    make_protocol(db, code="PROTO-ICU-E", enhanced=True, activate=False)


def _declare(db: Database, with_protocol: bool = True, severity: str = "high") -> None:
    outbreaks.declare_outbreak(
        db,
        ACTOR,
        "OUT-1",
        "HOSP-1",
        "intensive_care",
        "bacterial",
        severity,
        "2027-02-01T08:00",
        site_code="main",
        organism="example organism",
        enhanced_protocol_code="PROTO-ICU-E" if with_protocol else None,
        min_clearance_days=7,
        required_clearance_checks=2,
    )


def test_declare_generates_checklist_and_activates_enhanced(db: Database) -> None:
    _seed_outbreak(db)
    _declare(db)
    outbreak = outbreaks.get_outbreak(db, "OUT-1")
    assert outbreak["status"] == "declared"
    assert outbreak["enhanced_protocol_code"] == "PROTO-ICU-E"
    assert outbreak["enhanced_activated_at"] == "2027-02-01T08:00"
    assert ward_protocols.get_protocol(db, "PROTO-ICU-E")["status"] == "active"
    actions = outbreaks.list_outbreak_actions(db, "OUT-1")
    by_kind = {row["kind"]: row for row in actions}
    assert by_kind["ward_notification"]["due_at"] == "2027-02-01T10:00"
    assert by_kind["enhanced_laundry"]["status"] == "done"
    assert by_kind["quarantine_stock"]["due_at"] == "2027-02-01T16:00"
    assert by_kind["clearance_review"]["due_at"] == "2027-02-08T08:00"
    assert "theatre_review" not in by_kind  # only critical
    with pytest.raises(ConflictError, match="already open"):
        _declare(db)
    overdue = outbreaks.overdue_outbreak_actions(db, "2027-02-02T09:00")
    assert {row["kind"] for row in overdue} == {
        "ward_notification",
        "quarantine_stock",
        "extra_collection",
    }


def test_outbreak_blocks_standard_compliance_and_pack_issue(db: Database) -> None:
    _seed_outbreak(db)
    make_contract(db)
    make_delivery(db)
    make_pack_type(db)
    make_sterile_packs(db, ["SP-1"])
    _declare(db, with_protocol=False)
    # No enhanced protocol active: packs are not issued into the site.
    with pytest.raises(StateError, match="enhanced protocol is not active"):
        sterile_packs.issue_pack(db, ACTOR, "SP-1", "HOSP-1", "2027-02-02T09:00", site_code="main")
    # Standard protocol compliance fails critically mid-outbreak.
    check = protocol_compliance.run_compliance_check(
        db,
        ACTOR,
        "CHK-STD",
        "PROTO-ICU",
        "2027-02-02T09:00",
        delivery_code="D-HOSP-1",
    )
    assert check["result"] == "fail"
    assert check["score_bps"] == 6000
    # Activating enhanced protocol completes the action and unblocks.
    outbreak_response.activate_enhanced_protocol(
        db, ACTOR, "OUT-1", "PROTO-ICU-E", "2027-02-02T10:00"
    )
    issued = sterile_packs.issue_pack(
        db, ACTOR, "SP-1", "HOSP-1", "2027-02-02T11:00", site_code="main"
    )
    assert issued["status"] == "issued"


def test_action_decisions_and_containment(db: Database) -> None:
    _seed_outbreak(db)
    _declare(db)
    with pytest.raises(ConflictError, match="cannot be waived"):
        outbreak_response.decide_outbreak_action(
            db,
            ACTOR,
            "OUT-1",
            "quarantine_stock",
            "waived",
            "2027-02-01T12:00",
            note="skip",
        )
    with pytest.raises(ConflictError, match="still owes quarantine_stock"):
        outbreak_response.contain_outbreak(db, ACTOR, "OUT-1", "2027-02-01T12:00")
    outbreak_response.decide_outbreak_action(
        db,
        ACTOR,
        "OUT-1",
        "quarantine_stock",
        "done",
        "2027-02-01T13:00",
        cost_cents=1500,
    )
    contained = outbreak_response.contain_outbreak(db, ACTOR, "OUT-1", "2027-02-01T14:00")
    assert contained["status"] == "contained"
    assert contained["action_cost_cents"] == 1500
    with pytest.raises(StateError, match="already done"):
        outbreak_response.decide_outbreak_action(
            db, ACTOR, "OUT-1", "quarantine_stock", "done", "2027-02-01T15:00"
        )


def test_stock_quarantine_pools_and_dispositions(db: Database) -> None:
    _seed_outbreak(db)
    _declare(db)
    receive_stock(db, ACTOR, "SHT-H", 100)
    move_stock(db, ACTOR, "SHT-H", "plant", "customer", 60, customer_code="HOSP-1")
    quarantine = outbreak_stock.quarantine_stock(
        db,
        ACTOR,
        "Q-1",
        "SHT-H",
        "HOSP-1",
        25,
        "customer",
        "ward stock held",
        "2027-02-01T12:00",
        site_code="main",
        outbreak_code="OUT-1",
    )
    assert quarantine["unit_value_cents"] == 2400
    assert quarantine["total_value_cents"] == 60000
    assert pool_balance(db, "SHT-H", "customer", customer_code="HOSP-1") == 35
    with pytest.raises(ConflictError, match="insufficient"):
        outbreak_stock.quarantine_stock(
            db,
            ACTOR,
            "Q-2",
            "SHT-H",
            "HOSP-1",
            999,
            "customer",
            "too much",
            "2027-02-01T12:30",
            outbreak_code="OUT-1",
        )
    # High outbreak: quarantiner cannot decide.
    with pytest.raises(ConflictError, match="cannot be decided"):
        outbreak_stock.decide_quarantine(db, ACTOR, "Q-1", "destroyed", "2027-02-03T09:00")
    decided = outbreak_stock.decide_quarantine(
        db, "pat", "Q-1", "destroyed", "2027-02-03T09:00", note="incinerated"
    )
    assert decided["status"] == "destroyed"
    assert pool_balance(db, "SHT-H", "retired") == 25
    summary = outbreak_stock.quarantine_summary(db, "HOSP-1")
    assert summary["open_records"] == 0
    with pytest.raises(StateError, match="already destroyed"):
        outbreak_stock.decide_quarantine(db, "pat", "Q-1", "released", "2027-02-04T09:00")


def test_quarantine_release_and_reprocess_pools(db: Database) -> None:
    seed_hospital(db)
    receive_stock(db, ACTOR, "GOWN-1", 40)
    outbreak_stock.quarantine_stock(
        db,
        ACTOR,
        "Q-1",
        "GOWN-1",
        "HOSP-1",
        10,
        "plant",
        "suspect bale",
        "2027-02-01T09:00",
    )
    assert pool_balance(db, "GOWN-1", "plant") == 30
    outbreak_stock.decide_quarantine(db, ACTOR, "Q-1", "reprocessed", "2027-02-02T09:00")
    assert pool_balance(db, "GOWN-1", "wash") == 10
    outbreak_stock.quarantine_stock(
        db,
        ACTOR,
        "Q-2",
        "GOWN-1",
        "HOSP-1",
        5,
        "plant",
        "held",
        "2027-02-02T10:00",
    )
    outbreak_stock.decide_quarantine(db, ACTOR, "Q-2", "released", "2027-02-03T09:00")
    assert pool_balance(db, "GOWN-1", "plant") == 30


def test_clearance_requires_checks_time_and_actions(db: Database) -> None:
    _seed_outbreak(db)
    make_contract(db)
    make_delivery(db)
    _declare(db)
    for kind in ("ward_notification", "quarantine_stock", "extra_collection", "compliance_audit"):
        outbreak_response.decide_outbreak_action(
            db,
            ACTOR,
            "OUT-1",
            kind,
            "done",
            "2027-02-01T18:00",
            cost_cents=1000,
        )
    outbreak_response.contain_outbreak(db, ACTOR, "OUT-1", "2027-02-01T19:00")
    with pytest.raises(ConflictError, match="minimum clearance"):
        outbreak_clearance.clear_outbreak(db, ACTOR, "OUT-1", "2027-02-05T09:00", "looks clear")
    with pytest.raises(ConflictError, match="0/2 passing"):
        outbreak_clearance.clear_outbreak(db, ACTOR, "OUT-1", "2027-02-09T09:00", "looks clear")
    for code, at in (("CHK-C1", "2027-02-06T09:00"), ("CHK-C2", "2027-02-07T09:00")):
        check = protocol_compliance.run_compliance_check(
            db,
            ACTOR,
            code,
            "PROTO-ICU-E",
            at,
            delivery_code="D-HOSP-1",
            outbreak_code="OUT-1",
        )
        assert check["result"] == "pass"
        assert check["outbreak_code"] == "OUT-1"
    cleared = outbreak_clearance.clear_outbreak(
        db, ACTOR, "OUT-1", "2027-02-09T09:00", "two clear audits"
    )
    assert cleared["status"] == "cleared"
    assert cleared["enhanced_deactivated_at"] == "2027-02-09T09:00"
    assert ward_protocols.get_protocol(db, "PROTO-ICU-E")["status"] == "suspended"
    closed = outbreak_clearance.close_outbreak(
        db, ACTOR, "OUT-1", "2027-02-10T09:00", "response complete"
    )
    assert closed["status"] == "closed"
    assert closed["response_cost_cents"] == 4000
    costs = healthcare_reports.outbreak_costs(db, "2027-02-01", "2027-02-28")
    assert [
        (row["outbreak_code"], row["days_to_clear"], row["response_cost_cents"]) for row in costs
    ] == [("OUT-1", 8, 4000)]


def test_critical_outbreak_blocks_elective_cases(db: Database) -> None:
    _seed_outbreak(db)
    make_pack_type(db)
    make_procedure(db)
    _declare(db, severity="critical")
    actions = outbreaks.list_outbreak_actions(db, "OUT-1")
    assert "theatre_review" in {row["kind"] for row in actions}
    with pytest.raises(StateError, match="elective"):
        theatre_scheduling.schedule_case(
            db,
            ACTOR,
            "CASE-1",
            "HOSP-1",
            "main",
            "PROC-ORTHO",
            "2027-02-10T09:00",
            "T1",
            "REF-1",
            urgency="elective",
        )
    urgent = theatre_scheduling.schedule_case(
        db,
        ACTOR,
        "CASE-2",
        "HOSP-1",
        "main",
        "PROC-ORTHO",
        "2027-02-10T09:00",
        "T1",
        "REF-2",
        urgency="emergency",
    )
    assert urgent["status"] == "scheduled"


def test_quarantine_outbreak_packs_and_summary(db: Database) -> None:
    _seed_outbreak(db)
    make_pack_type(db)
    make_sterile_packs(db, ["SP-1", "SP-2"])
    _declare(db)
    sterile_packs.issue_pack(db, ACTOR, "SP-1", "HOSP-1", "2027-02-02T09:00", site_code="main")
    result = outbreak_stock.quarantine_outbreak_packs(db, ACTOR, "OUT-1", "2027-02-02T10:00")
    assert result["quarantined"] == 1
    assert result["pack_codes"] == ["SP-1"]
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "quarantined"
    summary = healthcare_reports.healthcare_summary(db, "2027-02-02", "HOSP-1")
    assert summary["active_protocols"] == 2
    assert summary["enhanced_protocols_active"] == 1
    assert summary["open_outbreaks"] == 1
    assert summary["sterile_packs_available"] == 1
    assert summary["sterile_value_cents"] == 2500
    report = health_report(db)
    names = {check["name"]: check["status"] for check in report["checks"]}
    assert names["healthcare_open_outbreaks"] == "warn"
    assert names["healthcare_sterile_without_expiry"] == "ok"
    assert names["healthcare_quarantine_value_arithmetic"] == "ok"


def test_declare_negatives(db: Database) -> None:
    _seed_outbreak(db)
    with pytest.raises(ValidationError):
        outbreaks.declare_outbreak(
            db,
            ACTOR,
            "OUT-X",
            "HOSP-1",
            "intensive_care",
            "prion",
            "high",
            "2027-02-01T08:00",
            site_code="main",
        )
    with pytest.raises(ConflictError, match="not an enhanced"):
        outbreaks.declare_outbreak(
            db,
            ACTOR,
            "OUT-X",
            "HOSP-1",
            "intensive_care",
            "viral",
            "high",
            "2027-02-01T08:00",
            site_code="main",
            enhanced_protocol_code="PROTO-ICU",
        )
