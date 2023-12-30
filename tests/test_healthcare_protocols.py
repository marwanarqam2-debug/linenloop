"""Ward protocols and compliance checks: rules, scores, findings."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from healthcare_seed import (
    make_contract,
    make_delivery,
    make_protocol,
    make_wash_batch,
    seed_hospital,
)
from linenloop import healthcare_reports, protocol_compliance, ward_protocols
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_protocol_lifecycle_and_estimated_cost(db: Database) -> None:
    seed_hospital(db)
    protocol = make_protocol(db)
    assert protocol["status"] == "active"
    assert protocol["requirement_lines"] == 2
    # 20 gowns at 300c + 40 sheets at 185c, exact cents.
    assert protocol["estimated_daily_cents"] == 20 * 300 + 40 * 185
    lines = ward_protocols.list_protocol_requirements(db, "PROTO-ICU")
    assert [(line["item_code"], line["daily_cents"]) for line in lines] == [
        ("GOWN-1", 6000),
        ("SHT-H", 7400),
    ]
    with pytest.raises(StateError) as exc:
        ward_protocols.set_protocol_requirement(db, ACTOR, "PROTO-ICU", "TWL-1", 5, 2)
    assert exc.value.code == "state"
    suspended = ward_protocols.set_protocol_status(db, ACTOR, "PROTO-ICU", "suspended")
    assert suspended["status"] == "suspended"
    ward_protocols.set_protocol_requirement(db, ACTOR, "PROTO-ICU", "TWL-1", 5, 2)
    assert ward_protocols.get_protocol(db, "PROTO-ICU")["requirement_lines"] == 3
    ward_protocols.set_protocol_status(db, ACTOR, "PROTO-ICU", "active")
    with pytest.raises(StateError):
        ward_protocols.set_protocol_status(db, ACTOR, "PROTO-ICU", "active")
    retired = ward_protocols.set_protocol_status(db, ACTOR, "PROTO-ICU", "retired")
    assert retired["retired_at"] is not None
    with pytest.raises(StateError):
        ward_protocols.set_protocol_status(db, ACTOR, "PROTO-ICU", "active")


def test_protocol_validation_negatives(db: Database) -> None:
    seed_hospital(db)
    make_customer(db, code="HTL-9", name="Hotel", kind="hotel")
    base = dict(
        customer_code="HOSP-1",
        ward_type="general",
        name="General",
        required_program="standard",
        bed_count=10,
        change_frequency_hours=24,
        max_turnaround_hours=48,
        effective_from="2027-01-01",
    )
    with pytest.raises(StateError):  # hotel is not a hospital
        ward_protocols.create_protocol(db, ACTOR, "P-HOTEL", **{**base, "customer_code": "HTL-9"})
    with pytest.raises(ValidationError):  # ICU must require sterile
        ward_protocols.create_protocol(
            db, ACTOR, "P-ICU", **{**base, "ward_type": "intensive_care"}
        )
    with pytest.raises(ValidationError):  # enhanced must be thermal
        ward_protocols.create_protocol(
            db, ACTOR, "P-ENH", **base, enhanced=True, barrier_required=True
        )
    with pytest.raises(ValidationError):  # enhanced must barrier-handle
        ward_protocols.create_protocol(
            db,
            ACTOR,
            "P-ENH2",
            **{**base, "required_program": "thermal_disinfect"},
            enhanced=True,
        )
    with pytest.raises(ValidationError):  # surcharge only when enhanced
        ward_protocols.create_protocol(db, ACTOR, "P-SUR", **base, surcharge_cents_per_kg=10)
    with pytest.raises(ValidationError):  # float cents refused, not rounded
        ward_protocols.create_protocol(
            db,
            ACTOR,
            "P-FLOAT",
            **{**base, "required_program": "thermal_disinfect"},
            enhanced=True,
            barrier_required=True,
            surcharge_cents_per_kg=10.5,  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):  # bool bed count refused
        ward_protocols.create_protocol(
            db,
            ACTOR,
            "P-BOOL",
            **{**base, "bed_count": True},  # type: ignore[dict-item]
        )
    with pytest.raises(NotFoundError):
        ward_protocols.get_protocol(db, "NOPE")


def test_protocol_activation_guards(db: Database) -> None:
    seed_hospital(db)
    ward_protocols.create_protocol(
        db,
        ACTOR,
        "P-EMPTY",
        "HOSP-1",
        "general",
        "General",
        "standard",
        10,
        24,
        48,
        "2027-01-01",
        site_code="main",
    )
    with pytest.raises(StateError, match="no requirements"):
        ward_protocols.set_protocol_status(db, ACTOR, "P-EMPTY", "active")
    make_protocol(db, code="P-ONE")
    make_protocol(db, code="P-TWO", activate=False)
    with pytest.raises(ConflictError, match="already governs"):
        ward_protocols.set_protocol_status(db, ACTOR, "P-TWO", "active")
    # A sterile protocol with no sterile requirement cannot activate.
    ward_protocols.create_protocol(
        db,
        ACTOR,
        "P-NOSTERILE",
        "HOSP-1",
        "surgical",
        "Surgical",
        "thermal_disinfect",
        10,
        12,
        24,
        "2027-01-01",
        site_code="main",
        sterile_required=True,
    )
    ward_protocols.set_protocol_requirement(db, ACTOR, "P-NOSTERILE", "SHT-H", 10, 5)
    with pytest.raises(StateError, match="no requirement is marked sterile"):
        ward_protocols.set_protocol_status(db, ACTOR, "P-NOSTERILE", "active")
    with pytest.raises(ValidationError, match="thermal"):
        ward_protocols.set_protocol_requirement(
            db, ACTOR, "P-NOSTERILE", "TWL-1", 5, 2, sterile_item=True
        )


def test_compliance_pass_on_good_delivery(db: Database) -> None:
    seed_hospital(db)
    make_protocol(db)
    make_contract(db)
    make_delivery(db)  # 12 gowns (min 10), 25 sheets (min 20)
    check = protocol_compliance.run_compliance_check(
        db,
        ACTOR,
        "CHK-1",
        "PROTO-ICU",
        "2027-02-02T09:00",
        delivery_code="D-HOSP-1",
    )
    assert check["result"] == "pass"
    assert check["score_bps"] == 10000
    assert check["status"] == "closed"
    assert check["checked_quantity"] == 37
    assert check["noncompliant_quantity"] == 0
    assert protocol_compliance.list_findings(db, check_code="CHK-1") == []


def test_compliance_findings_score_and_resolution(db: Database) -> None:
    seed_hospital(db)
    make_protocol(db)
    make_contract(db)
    # 4 gowns (short 6), 25 sheets, 3 unapproved towels, 2 damaged collected.
    make_delivery(
        db,
        deliver={"GOWN-1": 4, "SHT-H": 25, "TWL-1": 3},
        collect={"SHT-H": 10},
        damaged={"SHT-H": 2},
    )
    check = protocol_compliance.run_compliance_check(
        db,
        ACTOR,
        "CHK-2",
        "PROTO-ICU",
        "2027-02-02T09:00",
        delivery_code="D-HOSP-1",
    )
    assert check["result"] == "fail"
    # major shortfall 1500 + major damaged 1500 + minor unapproved 500.
    assert check["score_bps"] == 6500
    assert check["noncompliant_quantity"] == 6 + 2 + 3
    findings = protocol_compliance.list_findings(db, check_code="CHK-2")
    assert {(f["rule"], f["severity"]) for f in findings} == {
        ("quantity_shortfall", "major"),
        ("damaged_items", "major"),
        ("unapproved_item", "minor"),
    }
    for finding in findings:
        decided = protocol_compliance.resolve_finding(
            db, "pat", int(finding["id"]), "resolved", "corrected on next run"
        )
        assert decided["status"] == "resolved"
    assert protocol_compliance.get_compliance_check(db, "CHK-2")["status"] == "closed"
    with pytest.raises(StateError):
        protocol_compliance.resolve_finding(db, "pat", int(findings[0]["id"]), "resolved", "again")


def test_compliance_batch_program_and_failure(db: Database) -> None:
    seed_hospital(db)
    make_protocol(db)
    make_wash_batch(db, code="WB-STD", program="standard", item="TWL-1", quantity=5)
    check = protocol_compliance.run_compliance_check(
        db,
        ACTOR,
        "CHK-3",
        "PROTO-ICU",
        "2027-02-02T09:00",
        wash_batch_code="WB-STD",
    )
    assert check["result"] == "fail"
    assert check["score_bps"] == 6000  # one critical
    findings = protocol_compliance.list_findings(db, check_code="CHK-3")
    assert [(f["rule"], f["expected"], f["observed"]) for f in findings] == [
        ("wash_program", "thermal_disinfect", "standard")
    ]
    # The checker cannot close their own critical finding.
    with pytest.raises(ConflictError, match="checker who raised"):
        protocol_compliance.resolve_finding(
            db, ACTOR, int(findings[0]["id"]), "accepted", "looks fine"
        )
    protocol_compliance.resolve_finding(
        db, "pat", int(findings[0]["id"]), "accepted", "one-off, retrained"
    )
    make_wash_batch(db, code="WB-FAIL", quantity=5, fail=True)
    failed = protocol_compliance.run_compliance_check(
        db,
        ACTOR,
        "CHK-4",
        "PROTO-ICU",
        "2027-02-03T09:00",
        wash_batch_code="WB-FAIL",
    )
    assert failed["score_bps"] == 6000
    assert [f["rule"] for f in protocol_compliance.list_findings(db, check_code="CHK-4")] == [
        "batch_failed"
    ]


def test_compliance_negatives(db: Database) -> None:
    seed_hospital(db)
    make_protocol(db)
    make_contract(db)
    with pytest.raises(ValidationError, match="delivery and/or"):
        protocol_compliance.run_compliance_check(
            db, ACTOR, "CHK-X", "PROTO-ICU", "2027-02-02T09:00"
        )
    with pytest.raises(NotFoundError):
        protocol_compliance.run_compliance_check(
            db,
            ACTOR,
            "CHK-X",
            "PROTO-ICU",
            "2027-02-02T09:00",
            delivery_code="NOPE",
        )
    ward_protocols.set_protocol_status(db, ACTOR, "PROTO-ICU", "suspended")
    make_delivery(db)
    with pytest.raises(StateError, match="not active"):
        protocol_compliance.run_compliance_check(
            db,
            ACTOR,
            "CHK-X",
            "PROTO-ICU",
            "2027-02-02T09:00",
            delivery_code="D-HOSP-1",
        )


def test_compliance_summary_and_due_audit(db: Database) -> None:
    seed_hospital(db)
    make_protocol(db, audit_interval_days=30, effective_from="2027-01-01")
    make_contract(db)
    make_delivery(db)
    protocol_compliance.run_compliance_check(
        db,
        ACTOR,
        "CHK-1",
        "PROTO-ICU",
        "2027-01-15T09:00",
        delivery_code="D-HOSP-1",
    )
    summary = healthcare_reports.compliance_summary(db, "2027-01-01", "2027-01-31")
    assert summary["checks"] == 1
    assert summary["pass_rate_bps"] == 10000
    assert summary["average_score_bps"] == 10000
    empty = healthcare_reports.compliance_summary(db, "2027-03-01", "2027-03-31")
    assert empty["checks"] == 0
    assert empty["pass_rate_bps"] is None
    # Last check 2027-01-15 + 30 days = due 2027-02-14.
    assert healthcare_reports.protocols_due_audit(db, "2027-02-13") == []
    due = healthcare_reports.protocols_due_audit(db, "2027-02-20")
    assert [(row["code"], row["audit_due_on"], row["days_overdue"]) for row in due] == [
        ("PROTO-ICU", "2027-02-14", 6)
    ]
    coverage = healthcare_reports.ward_coverage(db, "HOSP-1")
    by_ward = {row["ward_type"]: row for row in coverage}
    assert by_ward["intensive_care"]["covered"] is True
    assert by_ward["maternity"]["covered"] is False
    assert len(coverage) == 12
