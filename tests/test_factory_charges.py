"""Factory charges, audits, compliance and overview."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from factory_seed import SECOND, closed_audit, factory_world
from linenloop import (
    factory_audits,
    factory_charges,
    factory_esd,
    factory_issues,
    factory_overview,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def test_charge_run_apportionment_exact(db: Database) -> None:
    factory_world(db)
    run = factory_charges.add_charge_run(
        db, ACTOR, "CHG-1", "PL-1", "2027-03-01", "2027-03-14", pool_cents=1000
    )
    # Six workers, weekly rates 4200+4200+3000+2500+2500+2500.
    assert run["weeks"] == 2
    assert run["worker_count"] == 6
    assert run["direct_cents"] == 37800
    assert run["total_cents"] == 38800
    lines = run["lines"]
    assert len(lines) == 5  # five (line, shift) groups
    assert sum(int(line["amount_cents"]) for line in lines) == 38800
    assert sum(int(line["shared_cents"]) for line in lines) == 1000
    # Pool by headcount: the two-fitter group takes 333, singles
    # 167/167/167/166 by largest remainder.
    assert sorted(int(line["shared_cents"]) for line in lines) == [166, 167, 167, 167, 333]
    pair = next(
        line for line in lines if line["line_code"] == "LN-ASSY" and line["shift_code"] == "SH-A"
    )
    assert pair["worker_count"] == 2
    assert pair["direct_cents"] == 10000
    assert pair["shared_cents"] == 333
    assert pair["amount_cents"] == 10333
    with pytest.raises(ConflictError, match="second person"):
        factory_charges.finalise_charge_run(db, ACTOR, "CHG-1", "2027-03-15")
    finalised = factory_charges.finalise_charge_run(db, SECOND, "CHG-1", "2027-03-15")
    assert finalised["status"] == "finalised"


def test_charge_run_period_rules(db: Database) -> None:
    factory_world(db)
    with pytest.raises(ValidationError, match="whole weeks"):
        factory_charges.add_charge_run(db, ACTOR, "CHG-X", "PL-1", "2027-03-01", "2027-03-10")
    factory_charges.add_charge_run(db, ACTOR, "CHG-1", "PL-1", "2027-03-01", "2027-03-07")
    with pytest.raises(ConflictError, match="already has charge run CHG-1"):
        factory_charges.add_charge_run(db, ACTOR, "CHG-2", "PL-1", "2027-03-01", "2027-03-07")


def test_audit_grade_cap_and_closure(db: Database) -> None:
    factory_world(db)
    closed_audit(db)
    audit = factory_audits.get_audit(db, "AUD-1")
    assert audit["score_bps"] == 9200
    assert audit["grade"] == "A"
    assert audit["status"] == "closed"
    # Same score, one critical finding: capped at C, action required.
    factory_audits.add_audit(db, ACTOR, "AUD-2", "PL-1", "esd", "sam", "2027-03-10")
    factory_audits.add_audit_section(db, ACTOR, "AUD-2", "testing", 46, 50)
    with pytest.raises(ValidationError, match="corrective action"):
        factory_audits.close_audit(db, SECOND, "AUD-2", "2027-03-12", critical_count=1)
    closed = factory_audits.close_audit(
        db,
        SECOND,
        "AUD-2",
        "2027-03-12",
        critical_count=1,
        corrective_action="retest all smocks",
    )
    assert closed["grade"] == "C"


def test_compliance_and_overview(db: Database) -> None:
    factory_world(db)
    factory_esd.add_esd_test(db, ACTOR, "ESD-1", "G-E1", "2027-03-02", 5000000)
    report = factory_audits.compliance_report(db, "PL-1", "2027-03-10")
    assert report["active_workers"] == 6
    assert report["overdue_issues"] == 0
    assert report["esd_overdue"] == 0
    assert report["locker_occupancy_bps"] == 10000
    assert report["compliant"] is True
    overview = factory_overview.factory_overview(db, "2027-03-10")
    assert overview["active_plants"] == 1
    assert overview["ready"] is True
    # An overdue issue and a draft charge run make it unready.
    factory_issues.add_issue(db, ACTOR, "ISS-1", "W-4", "G-A1", "2027-03-01", "2027-03-08")
    factory_charges.add_charge_run(db, ACTOR, "CHG-1", "PL-1", "2027-03-01", "2027-03-07")
    overview = factory_overview.factory_overview(db, "2027-03-10")
    assert overview["overdue_issues"] == 1
    assert overview["draft_charge_runs"] == 1
    assert overview["ready"] is False
    report = factory_audits.compliance_report(db, "PL-1", "2027-03-10")
    assert report["compliant"] is False
