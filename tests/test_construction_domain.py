"""Construction domain behaviour: programme, hire, subs, welfare, PPE."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from construction_seed import (
    CHECKER,
    INSPECTOR,
    SETTLER,
    construction_world,
    hire_contract,
    subcontractor,
    welfare_unit,
)
from linenloop import (
    construction_garments,
    construction_hire,
    construction_offhire,
    construction_reports,
    construction_sites,
    construction_sub_settle,
    construction_subs,
    construction_welfare,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_site_lifecycle_and_headcount(db: Database) -> None:
    construction_world(db)
    site = construction_sites.get_site(db, "SITE-1")
    assert site["status"] == "active"
    assert site["crew_count"] == 3
    assert site["headcount"] == 15
    assert [row["code"] for row in construction_sites.list_crews(db, "SITE-1")] == [
        "CRW-CA",
        "CRW-EL",
        "CRW-GW",
    ]
    assert len(construction_sites.list_workers(db, "CRW-EL")) == 1
    with pytest.raises(ConflictError):
        construction_sites.add_site(db, ACTOR, "SITE-1", "BLD-01", "Dup", "2027-01-01")
    with pytest.raises(StateError):
        construction_sites.set_site_status(db, ACTOR, "SITE-1", "active")
    with pytest.raises(ValidationError):
        construction_sites.add_crew(db, ACTOR, "CRW-X", "SITE-1", "wizardry", "W", 2)


def test_garment_issue_exchange_and_partial_return(db: Database) -> None:
    construction_world(db)
    issue = construction_garments.issue_garments(
        db, ACTOR, "ISS-1", "W-001", "OVR-1", 5, "2027-02-01", soil_class="heavy"
    )
    assert issue["due_on"] == "2027-02-08"  # site cadence of 7 days
    assert issue["surcharge_bps"] == 1500
    assert issue["unit_charge_cents"] == 300
    # Contaminated soil is refused without a respirator profile.
    with pytest.raises(ConflictError):
        construction_garments.issue_garments(
            db,
            ACTOR,
            "ISS-2",
            "W-002",
            "OVR-1",
            1,
            "2027-02-01",
            soil_class="contaminated",
        )
    partial = construction_garments.return_garments(db, ACTOR, "ISS-1", "2027-02-08", 3)
    assert partial["status"] == "partial"
    assert partial["base_cents"] == 900
    assert partial["surcharge_cents"] == 135  # 15% of base
    assert partial["charge_cents"] == 1035
    overdue = construction_garments.exchange_due(db, "2027-02-10", "SITE-1")
    assert [row["code"] for row in overdue] == ["ISS-1"]
    assert overdue[0]["days_overdue"] == 2
    assert overdue[0]["outstanding"] == 2
    with pytest.raises(ConflictError):
        construction_garments.return_garments(db, ACTOR, "ISS-1", "2027-02-10", 3)
    # Site cannot complete with garments still out.
    with pytest.raises(StateError):
        construction_sites.set_site_status(db, ACTOR, "SITE-1", "completed")
    done = construction_garments.return_garments(
        db, ACTOR, "ISS-1", "2027-02-10", 1, lost_quantity=1
    )
    assert done["status"] == "returned"
    assert done["lost_cents"] == 4500
    construction_sites.set_site_status(db, ACTOR, "SITE-1", "completed")


def test_ppe_compliance_latest_check_wins(db: Database) -> None:
    construction_world(db)
    report = construction_garments.ppe_compliance(db, "2027-02-01")
    assert report["workers"] == 3
    assert report["noncompliant_count"] == 3  # never checked is not compliant
    construction_garments.record_ppe_check(
        db, ACTOR, "PPE-1", "W-001", "respirator", "2027-01-15", "2027-07-15", "pass"
    )
    construction_garments.record_ppe_check(
        db, ACTOR, "PPE-2", "W-002", "helmet", "2027-01-15", "2027-07-15", "pass"
    )
    construction_garments.record_ppe_check(
        db, ACTOR, "PPE-3", "W-002", "helmet", "2027-01-20", "2027-07-20", "fail"
    )
    construction_garments.record_ppe_check(
        db, ACTOR, "PPE-4", "W-003", "hi_vis", "2026-06-01", "2026-12-01", "pass"
    )
    report = construction_garments.ppe_compliance(db, "2027-02-01", "SITE-1")
    assert report["compliant"] == 1
    reasons = {row["worker_code"]: row["reason"] for row in report["noncompliant"]}
    assert reasons == {"W-002": "failed", "W-003": "expired"}


def test_hire_lifecycle_and_item_state(db: Database) -> None:
    construction_world(db)
    hire_contract(db)
    assert construction_hire.get_hire_item(db, "MIX-1")["status"] == "reserved"
    with pytest.raises(ConflictError):
        construction_hire.add_hire_contract(
            db, ACTOR, "HIRE-2", "SITE-1", "MIX-1", "2027-02-02", "2027-02-03"
        )
    with pytest.raises(StateError):
        construction_offhire.inspect_hire(
            db,
            ACTOR,
            "INS-0",
            "HIRE-1",
            "offhire",
            "good",
            "2027-02-03",
            INSPECTOR,
        )
    out = construction_offhire.inspect_hire(
        db, ACTOR, "INS-1", "HIRE-1", "checkout", "good", "2027-02-01", INSPECTOR
    )
    assert out["status"] == "on_hire"
    assert construction_hire.get_hire_item(db, "MIX-1")["status"] == "on_hire"
    with pytest.raises(ValidationError):
        construction_offhire.inspect_hire(
            db,
            ACTOR,
            "INS-2",
            "HIRE-1",
            "offhire",
            "damaged",
            "2027-02-04",
            INSPECTOR,
        )  # damaged needs a damage charge
    back = construction_offhire.inspect_hire(
        db,
        ACTOR,
        "INS-2",
        "HIRE-1",
        "offhire",
        "damaged",
        "2027-02-04",
        INSPECTOR,
        damage_cents=3000,
    )
    assert back["status"] == "returned"
    assert back["hire_days"] == 4  # inclusive of both ends
    assert back["hire_cents"] == 10000
    assert back["total_cents"] == 13000
    # Damaged plant goes to maintenance, not back to the pool.
    assert construction_hire.get_hire_item(db, "MIX-1")["status"] == "maintenance"
    report = construction_offhire.hire_report(db, "2027-02-01", "2027-02-28")
    assert report["contracts"] == 1
    assert report["awaiting_settlement"] == 1
    assert report["total_cents"] == 13000


def test_subcontractor_batch_flow(db: Database) -> None:
    construction_world(db)
    subcontractor(db)
    with pytest.raises(ConflictError):
        construction_subs.send_batch(
            db, ACTOR, "BAT-0", "SUB-1", "SITE-1", 2001, "2027-02-01", "2027-02-02"
        )  # 1000/day over a 2-day window
    batch = construction_subs.send_batch(
        db,
        ACTOR,
        "BAT-1",
        "SUB-1",
        "SITE-1",
        1000,
        "2027-02-01",
        "2027-02-03",
        soil_class="heavy",
    )
    assert batch["rate_cents_per_piece"] == 120
    returned = construction_subs.return_batch(
        db, ACTOR, "BAT-1", "2027-02-03", 980, rejected_pieces=30
    )
    assert returned["accepted_pieces"] == 950
    check = construction_sub_settle.check_batch(
        db, ACTOR, "CHK-1", "BAT-1", 200, 16, "2027-02-04", CHECKER
    )
    assert check["defect_bps"] == 800
    assert check["verdict"] == "fail"  # threshold is 500 bps
    assert construction_subs.get_batch(db, "BAT-1")["status"] == "checked"
    with pytest.raises(StateError):
        construction_sub_settle.check_batch(
            db, ACTOR, "CHK-2", "BAT-1", 10, 0, "2027-02-04", CHECKER
        )


def test_welfare_servicing_cadence(db: Database) -> None:
    construction_world(db)
    welfare_unit(db)
    unit = construction_welfare.get_welfare_unit(db, "WEL-1")
    assert unit["next_service_on"] == "2027-01-08"
    overdue = construction_welfare.welfare_overdue(db, "2027-01-10")
    assert [row["code"] for row in overdue] == ["WEL-1"]
    assert overdue[0]["days_overdue"] == 2
    service = construction_welfare.service_welfare_unit(
        db, ACTOR, "SVC-1", "WEL-1", "2027-01-10", towels_exchanged=38
    )
    assert service["total_cents"] == 4800
    assert service["next_service_on"] == "2027-01-17"
    assert construction_welfare.welfare_overdue(db, "2027-01-10") == []
    with pytest.raises(ValidationError):
        construction_welfare.service_welfare_unit(db, ACTOR, "SVC-2", "WEL-1", "2027-01-09")


def test_overview_readiness(db: Database) -> None:
    construction_world(db)
    hire_contract(db)
    welfare_unit(db)
    construction_garments.issue_garments(db, ACTOR, "ISS-1", "W-001", "OVR-1", 2, "2027-01-01")
    overview = construction_reports.construction_overview(db, "2027-01-20")
    assert overview["active_sites"] == 1
    assert overview["overdue_exchanges"] == 1
    assert overview["welfare_overdue"] == 1
    assert overview["ppe_noncompliant"] == 3
    assert overview["ready"] is False
    assert SETTLER  # seed actors are part of the round's vocabulary


def test_mutations_are_audited_with_actor(db: Database) -> None:
    construction_world(db)
    rows = db.query(
        "SELECT actor, action FROM audit_log WHERE entity LIKE 'construction%' ORDER BY id"
    )
    assert rows
    assert {row["actor"] for row in rows} == {ACTOR}
    actions = {row["action"] for row in rows}
    assert "construction_site.create" in actions
    assert "construction_site.status" in actions
    with pytest.raises(ValidationError):
        construction_sites.add_crew(db, "  ", "CRW-X", "SITE-1", "steel", "S", 2)
