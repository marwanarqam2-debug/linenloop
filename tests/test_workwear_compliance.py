"""PPE compliance computation and non-compliance escalation."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import ppe_compliance, ppe_escalations, ppe_inspections, ppe_issues
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from workwear_seed import CUSTOMER, SITE, make_asset, make_category, make_requirement, seed_workwear


def _compliant_wearer(db: Database, wearer: str = "W-1") -> None:
    make_asset(db, f"RESP-{wearer}")
    ppe_issues.issue_asset(db, ACTOR, f"ISS-{wearer}", f"RESP-{wearer}", wearer, "2027-01-10")
    ppe_inspections.record_fit_test(
        db,
        ACTOR,
        f"FIT-{wearer}",
        wearer,
        "RESP",
        "2027-01-05",
        "2028-01-05",
        "pass",
        "quantitative",
    )


def test_no_requirements_is_stated_compliant(db: Database) -> None:
    seed_workwear(db)
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-02-01")
    assert row["compliant"] is True
    assert row["requirements"] == []
    assert row["problem_count"] == 0


def test_missing_and_fit_test_problems(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-02-01")
    assert row["compliant"] is False
    line = row["requirements"][0]
    assert line["required"] == 1
    assert line["valid_held"] == 0
    assert line["shortfall"] == 1
    assert line["problems"] == ["missing", "fit_test"]
    assert line["fit_test_ok"] is False


def test_compliant_wearer(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    _compliant_wearer(db)
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-02-01")
    assert row["compliant"] is True
    line = row["requirements"][0]
    assert line["valid_assets"] == ["RESP-W-1"]
    assert line["problems"] == []


def test_expired_holding_is_named(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    make_asset(db, expires_on="2027-03-01")
    ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10")
    ppe_inspections.record_fit_test(
        db, ACTOR, "FIT-1", "W-1", "RESP", "2027-01-05", "2028-01-05", "pass", "quantitative"
    )
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-03-02")
    line = row["requirements"][0]
    assert line["problems"] == ["expired"]
    assert line["invalid_assets"] == [{"asset_code": "RESP-001", "reasons": ["expired"]}]
    # On the expiry date itself the asset still counts.
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-03-01")
    assert row["compliant"] is True


def test_inspection_overdue_holding(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    _compliant_wearer(db)  # manufactured 2027-01-01, inspection due 2027-04-01
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-04-02")
    assert row["requirements"][0]["problems"] == ["inspection_overdue"]
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-04-01")
    assert row["compliant"] is True


def test_quantity_requirement_shortfall(db: Database) -> None:
    seed_workwear(db)
    make_category(db, "GLOVE", fit_test=False)
    make_requirement(db, "REQ-GLOVE", category="GLOVE", quantity=2)
    make_asset(db, "GLOVE-001", category="GLOVE")
    ppe_issues.issue_asset(db, ACTOR, "ISS-1", "GLOVE-001", "W-1", "2027-01-10")
    row = ppe_compliance.wearer_compliance(db, "W-1", "2027-02-01")
    line = row["requirements"][0]
    assert (line["required"], line["valid_held"], line["shortfall"]) == (2, 1, 1)
    assert line["fit_test_required"] is False
    assert line["fit_test_ok"] is None


def test_requirement_effective_window(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    from linenloop import ppe_categories

    ppe_categories.add_requirement(
        db,
        ACTOR,
        "REQ-RESP",
        CUSTOMER,
        "RESP",
        1,
        "2027-06-01",
        site_code=SITE,
        effective_to="2027-12-31",
    )
    assert ppe_compliance.wearer_compliance(db, "W-1", "2027-05-31")["requirements"] == []
    assert len(ppe_compliance.wearer_compliance(db, "W-1", "2027-06-01")["requirements"]) == 1
    assert ppe_compliance.wearer_compliance(db, "W-1", "2028-01-01")["requirements"] == []


def test_site_compliance_rollup(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    _compliant_wearer(db, "W-1")
    report = ppe_compliance.site_compliance(db, CUSTOMER, "2027-02-01", site_code=SITE)
    assert report["wearers"] == 2
    assert report["compliant_wearers"] == 1
    assert report["non_compliant_wearers"] == 1
    assert report["compliance_bps"] == 5000
    assert [row["wearer_code"] for row in report["rows"]] == ["W-1", "W-2"]


def test_site_compliance_empty_is_unmeasured(db: Database) -> None:
    from conftest import make_customer

    make_customer(db, code="EMPTY-1", name="Empty", kind="other")
    report = ppe_compliance.site_compliance(db, "EMPTY-1", "2027-02-01")
    assert report["wearers"] == 0
    assert report["compliance_bps"] is None


def test_escalation_sweep_idempotent(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    _compliant_wearer(db, "W-1")
    result = ppe_escalations.escalate_non_compliance(
        db, ACTOR, CUSTOMER, "2027-02-01", 7, site_code=SITE
    )
    assert result["non_compliant_wearers"] == 1
    assert result["created"] == ["ESC-0001", "ESC-0002"]  # missing + fit_test for W-2
    assert result["already_open"] == []
    assert result["open_total"] == 2
    again = ppe_escalations.escalate_non_compliance(
        db, ACTOR, CUSTOMER, "2027-02-02", 7, site_code=SITE
    )
    assert again["created"] == []
    assert again["already_open"] == ["ESC-0001", "ESC-0002"]
    rows = ppe_escalations.list_escalations(db, status="open")
    assert [(row["code"], row["reason_kind"], row["severity"], row["due_on"]) for row in rows] == [
        ("ESC-0001", "missing", "high", "2027-02-08"),
        ("ESC-0002", "fit_test", "medium", "2027-02-08"),
    ]


def test_escalation_decisions(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    escalation = ppe_escalations.open_escalation(
        db, ACTOR, "ESC-X", "W-1", "RESP", "expired", "2027-02-01", "2027-02-08"
    )
    assert escalation["severity"] == "critical"
    with pytest.raises(StateError):  # duplicate open
        ppe_escalations.open_escalation(
            db, ACTOR, "ESC-Y", "W-1", "RESP", "expired", "2027-02-01", "2027-02-08"
        )
    acked = ppe_escalations.decide_escalation(db, "pat", "ESC-X", "acknowledged")
    assert acked["acknowledged_by"] == "pat"
    with pytest.raises(ValidationError):  # resolution required
        ppe_escalations.decide_escalation(db, ACTOR, "ESC-X", "resolved", resolved_on="2027-02-05")
    with pytest.raises(StateError):  # date required
        ppe_escalations.decide_escalation(db, ACTOR, "ESC-X", "resolved", resolution="reissued")
    resolved = ppe_escalations.decide_escalation(
        db, ACTOR, "ESC-X", "resolved", resolution="reissued RESP-009", resolved_on="2027-02-05"
    )
    assert resolved["status"] == "resolved"
    with pytest.raises(StateError):
        ppe_escalations.decide_escalation(
            db, ACTOR, "ESC-X", "waived", resolution="x", resolved_on="2027-02-06"
        )


def test_escalation_waive_and_overdue(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    ppe_escalations.open_escalation(
        db, ACTOR, "ESC-1", "W-1", "RESP", "missing", "2027-02-01", "2027-02-08"
    )
    ppe_escalations.open_escalation(
        db, ACTOR, "ESC-2", "W-2", "RESP", "missing", "2027-02-01", "2027-03-01"
    )
    overdue = ppe_escalations.overdue_escalations(db, "2027-02-18")
    assert [(row["code"], row["days_overdue"]) for row in overdue] == [("ESC-1", 10)]
    waived = ppe_escalations.decide_escalation(
        db,
        ACTOR,
        "ESC-1",
        "waived",
        resolution="role changed, no longer required",
        resolved_on="2027-02-18",
    )
    assert waived["status"] == "waived"
    assert ppe_escalations.overdue_escalations(db, "2027-02-18") == []
    # After waiving, a fresh escalation for the same gap may open.
    reopened = ppe_escalations.open_escalation(
        db, ACTOR, "ESC-3", "W-1", "RESP", "missing", "2027-02-19", "2027-02-26"
    )
    assert reopened["status"] == "open"


def test_sweep_grace_days_validated(db: Database) -> None:
    seed_workwear(db)
    with pytest.raises(ValidationError):
        ppe_escalations.escalate_non_compliance(db, ACTOR, CUSTOMER, "2027-02-01", -1)
    result = ppe_escalations.escalate_non_compliance(db, ACTOR, CUSTOMER, "2027-02-01", 0)
    assert result["open_total"] == 0  # no requirements, nobody non-compliant
