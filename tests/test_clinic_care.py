"""Wearers, care visits, compliance evaluation and the overview."""

from __future__ import annotations

import pytest

from clinic_seed import SECOND, care_world, clinic_world, dental_world
from conftest import ACTOR
from linenloop import (
    clinic_compliance,
    clinic_exchanges,
    clinic_overview,
    clinic_quarantine,
    clinic_visits,
    clinic_wearers,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def test_wearer_cycle_due_and_exchange(db: Database) -> None:
    dental_world(db)
    due = clinic_wearers.due_wearers(db, "2027-02-10", "DENT-1")
    assert [(row["code"], row["due_on"], row["days_overdue"]) for row in due] == [
        ("WEAR-1", "2027-02-08", 2)
    ]
    moved = clinic_wearers.set_wearer_status(db, ACTOR, "WEAR-1", "exchanged", on="2027-02-10")
    assert moved["last_exchange_on"] == "2027-02-10" and moved["status"] == "active"
    assert clinic_wearers.due_wearers(db, "2027-02-10", "DENT-1") == []
    with pytest.raises(ConflictError, match="cannot predate"):
        clinic_wearers.set_wearer_status(db, ACTOR, "WEAR-1", "exchanged", on="2027-02-09")
    with pytest.raises(ValidationError, match="role"):
        clinic_wearers.add_wearer(
            db, ACTOR, "WEAR-2", "PROG-UNI", "SYN-202", "paramedic", "L", 3, 7, "2027-02-10"
        )


def test_visit_completion_links_exact_exchange(db: Database) -> None:
    care_world(db)
    visit = clinic_visits.get_visit(db, "VIS-1")
    assert visit["status"] == "completed" and visit["exchange_code"] == "EX-C1"
    clinic_visits.add_visit(db, ACTOR, "VIS-2", "PROG-HOME", "HOME-1", "2027-02-12", "SYN-601")
    with pytest.raises(ConflictError, match="already has visit VIS-2"):
        clinic_visits.add_visit(db, ACTOR, "VIS-3", "PROG-HOME", "HOME-1", "2027-02-12", "SYN-602")
    with pytest.raises(ConflictError, match="needs its visit-exchange"):
        clinic_visits.move_visit(db, ACTOR, "VIS-2", "completed")
    with pytest.raises(ConflictError, match="does not service"):
        clinic_visits.move_visit(db, ACTOR, "VIS-2", "completed", exchange_code="EX-C1")
    missed = clinic_visits.move_visit(db, ACTOR, "VIS-2", "missed")
    assert missed["status"] == "missed"
    rescheduled = clinic_visits.move_visit(db, ACTOR, "VIS-2", "scheduled")
    assert rescheduled["status"] == "scheduled"
    rows = clinic_visits.list_visits(db, programme_code="PROG-HOME", status="completed")
    assert [row["code"] for row in rows] == ["VIS-1"]


def test_visit_exchange_reference_rules(db: Database) -> None:
    care_world(db)
    with pytest.raises(ValidationError, match="synthetic code"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-C2",
            "PROG-HOME",
            "HOME-1",
            "visit_exchange",
            "2027-02-12T09:00",
            "sheet=6:6:0",
            reference_code="Mrs Smith",
        )


def test_compliance_fail_then_pass(db: Database) -> None:
    dental_world(db)
    check = clinic_compliance.evaluate_compliance(db, ACTOR, "CHK-1", "DENT-1", "2027-02-10T09:00")
    assert check["verdict"] == "fail"
    assert check["overdue_quarantine_count"] == 1
    assert check["due_wearer_count"] == 1
    assert check["finding_count"] == 2
    kinds = {finding["finding_kind"] for finding in check["findings"]}
    assert kinds == {"decon_overdue", "uniform_due"}
    # Clear the decon case and cycle the uniform: the site passes.
    clinic_quarantine.move_quarantine(db, ACTOR, "EX-2-Q", "decon", on="2027-02-10T10:00")
    clinic_quarantine.move_quarantine(db, SECOND, "EX-2-Q", "cleared", on="2027-02-10T12:00")
    clinic_wearers.set_wearer_status(db, ACTOR, "WEAR-1", "exchanged", on="2027-02-10")
    passed = clinic_compliance.evaluate_compliance(db, ACTOR, "CHK-2", "DENT-1", "2027-02-10T13:00")
    assert passed["verdict"] == "pass" and passed["finding_count"] == 0
    rows = clinic_compliance.list_compliance(db, site_code="DENT-1", verdict="fail")
    assert [row["code"] for row in rows] == ["CHK-1"]


def test_compliance_scopes(db: Database) -> None:
    dental_world(db)
    sterile = clinic_compliance.evaluate_compliance(
        db, ACTOR, "CHK-S", "DENT-1", "2027-02-10T09:00", scope="sterile"
    )
    assert sterile["verdict"] == "pass"  # PACK-1 expires 3 March
    decon = clinic_compliance.evaluate_compliance(
        db, ACTOR, "CHK-D", "DENT-1", "2027-02-10T09:00", scope="decon"
    )
    assert decon["verdict"] == "fail" and decon["overdue_quarantine_count"] == 1
    with pytest.raises(ValidationError, match="compliance scope"):
        clinic_compliance.evaluate_compliance(
            db, ACTOR, "CHK-X", "DENT-1", "2027-02-10T09:00", scope="everything"
        )


def test_overview_ready_logic(db: Database) -> None:
    clinic_world(db)
    overview = clinic_overview.clinic_overview(db, "2027-02-10")
    assert overview["active_sites"] == 3
    assert overview["dental_sites"] == 1 and overview["ambulance_sites"] == 1
    assert overview["care_home_sites"] == 1
    assert overview["overdue_quarantines"] == 2  # EX-2-Q and EX-A2-Q
    assert overview["ready"] is False
    for code in ("EX-2-Q", "EX-A2-Q"):
        clinic_quarantine.move_quarantine(db, ACTOR, code, "decon", on="2027-02-10T10:00")
        clinic_quarantine.move_quarantine(db, SECOND, code, "cleared", on="2027-02-10T12:00")
    ready = clinic_overview.clinic_overview(db, "2027-02-10")
    assert ready["ready"] is True and ready["decon_breached_cases"] == 2
    assert ready["outstanding_pieces"] > 0


def test_reporting_views(db: Database) -> None:
    clinic_world(db)
    utilisation = clinic_overview.programme_utilisation(db, "2027-02-01", "2027-02-28", "DENT-1")
    by_code = {row["programme_code"]: row for row in utilisation}
    assert by_code["PROG-CHAIR"]["exchange_count"] == 2
    assert by_code["PROG-CHAIR"]["delivered_qty"] == 60
    # 2 flagged of 28 collected = 714 bps, rounded half away from zero.
    assert by_code["PROG-CHAIR"]["flagged_bps"] == 714
    assert by_code["PROG-STER"]["exchange_count"] == 0
    summary = clinic_overview.exchange_summary(db, "2027-02-01", "2027-02-28")
    kinds = {(row["exchange_kind"], row["status"]) for row in summary}
    assert ("hospital_exchange", "reconciled") in kinds
    assert ("visit_exchange", "reconciled") in kinds
    stock = clinic_overview.pack_stock(db, "DENT-1")
    assert [(row["pack_kind"], row["status"], row["pack_count"]) for row in stock] == [
        ("minor_ops", "sterile", 1)
    ]
    ageing = clinic_overview.quarantine_ageing(db, "2027-02-10T08:00")
    assert ageing["cases"]["overdue_24h"] == 1  # EX-2-Q, exactly 24h over
    assert ageing["cases"]["overdue_beyond"] == 1  # EX-A2-Q, 106h over
    assert ageing["pieces"]["overdue_24h"] == 2
    wearers = clinic_overview.wearer_summary(db, "DENT-1")
    assert [(row["role"], row["wearer_count"], row["sets_issued"]) for row in wearers] == [
        ("nurse", 1, 5)
    ]
