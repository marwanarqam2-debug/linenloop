"""PPE categories, requirements, assets, issues, inspections, fit tests."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import ppe_assets, ppe_categories, ppe_inspections, ppe_issues
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.uniforms import set_wearer_status
from workwear_seed import CUSTOMER, SITE, make_asset, make_category, make_requirement, seed_workwear


def test_category_rules(db: Database) -> None:
    seed_workwear(db)
    category = make_category(db)
    assert category["inspection_interval_days"] == 90
    assert category["requires_fit_test"] == 1
    with pytest.raises(ConflictError):
        make_category(db)
    with pytest.raises(ValidationError):
        ppe_categories.add_category(db, ACTOR, "X-1", "X", "nose", 90)
    with pytest.raises(ValidationError):
        ppe_categories.add_category(db, ACTOR, "X-2", "X", "head", 0)
    with pytest.raises(StateError):
        # Service life shorter than one inspection interval.
        ppe_categories.add_category(db, ACTOR, "X-3", "X", "head", 90, max_service_days=30)
    assert [row["code"] for row in ppe_categories.list_categories(db)] == ["RESP"]
    with pytest.raises(NotFoundError):
        ppe_categories.get_category(db, "NOPE")


def test_category_retire_guards(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    with pytest.raises(ConflictError):
        ppe_categories.set_category_status(db, ACTOR, "RESP", "retired")
    ppe_categories.set_requirement_status(db, ACTOR, "REQ-RESP", "retired")
    make_asset(db)
    ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10")
    with pytest.raises(ConflictError):
        ppe_categories.set_category_status(db, ACTOR, "RESP", "retired")
    ppe_issues.return_asset(db, ACTOR, "ISS-1", "2027-01-20", "serviceable")
    retired = ppe_categories.set_category_status(db, ACTOR, "RESP", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        ppe_categories.set_category_status(db, ACTOR, "RESP", "retired")
    with pytest.raises(StateError):
        make_asset(db, "RESP-002")


def test_requirement_scope_and_overlap(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    requirement = make_requirement(db)
    assert requirement["site_code"] == SITE
    assert requirement["min_quantity"] == 1
    with pytest.raises(ConflictError):
        make_requirement(db, "REQ-2")
    # A different department is a different scope: allowed.
    other = ppe_categories.add_requirement(
        db,
        ACTOR,
        "REQ-3",
        CUSTOMER,
        "RESP",
        2,
        "2027-01-01",
        site_code=SITE,
        department="warehouse",
    )
    assert other["min_quantity"] == 2
    with pytest.raises(ValidationError):
        ppe_categories.add_requirement(db, ACTOR, "REQ-4", CUSTOMER, "RESP", 0, "2027-01-01")
    with pytest.raises(ValidationError):
        ppe_categories.add_requirement(
            db, ACTOR, "REQ-5", CUSTOMER, "RESP", 1, "2027-06-01", effective_to="2027-01-01"
        )
    rows = ppe_categories.list_requirements(db, customer_code=CUSTOMER)
    assert [row["code"] for row in rows] == ["REQ-3", "REQ-RESP"]


def test_asset_expiry_derivation(db: Database) -> None:
    seed_workwear(db)
    make_category(db)  # 90-day interval, 1095-day service life
    asset = make_asset(db, manufactured_on="2027-01-01")
    assert asset["expires_on"] == "2029-12-31"
    assert asset["next_inspection_on"] == "2027-04-01"
    assert asset["status"] == "in_stock"
    # Shorter explicit expiry wins; longer is refused.
    short = make_asset(db, "RESP-002", expires_on="2028-01-01")
    assert short["expires_on"] == "2028-01-01"
    with pytest.raises(StateError):
        make_asset(db, "RESP-003", expires_on="2031-01-01")
    with pytest.raises(ValidationError):
        make_asset(db, "RESP-004", manufactured_on="01/01/2027")


def test_asset_without_service_life_needs_expiry(db: Database) -> None:
    seed_workwear(db)
    make_category(db, "VEST", service_days=None, fit_test=False)
    with pytest.raises(StateError):
        make_asset(db, "VEST-001", category="VEST")
    asset = make_asset(db, "VEST-001", category="VEST", expires_on="2028-06-01")
    assert asset["expires_on"] == "2028-06-01"


def test_asset_serial_and_piece_uniqueness(db: Database) -> None:
    from linenloop.pieces import register_piece

    seed_workwear(db)
    make_category(db)
    make_asset(db, serial="SN-1")
    with pytest.raises(ConflictError):
        make_asset(db, "RESP-002", serial="SN-1")
    register_piece(db, ACTOR, "JKT-0001", "JKT-01")
    linked = make_asset(db, "RESP-003", piece_tag="JKT-0001")
    assert linked["piece_tag"] == "JKT-0001"
    assert linked["item_code"] == "JKT-01"
    with pytest.raises(ConflictError):
        make_asset(db, "RESP-004", piece_tag="JKT-0001")


def test_issue_and_return_serviceable(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db)
    issue = ppe_issues.issue_asset(
        db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10", due_back_on="2027-07-10"
    )
    assert issue["status"] == "issued"
    assert ppe_assets.get_asset(db, "RESP-001")["status"] == "issued"
    assert [row["asset_code"] for row in ppe_issues.wearer_holdings(db, "W-1")] == ["RESP-001"]
    with pytest.raises(StateError):
        ppe_issues.issue_asset(db, ACTOR, "ISS-2", "RESP-001", "W-2", "2027-01-11")
    returned = ppe_issues.return_asset(db, ACTOR, "ISS-1", "2027-02-01", "serviceable")
    assert returned["status"] == "returned"
    assert returned["return_condition"] == "serviceable"
    assert ppe_assets.get_asset(db, "RESP-001")["status"] == "in_stock"
    with pytest.raises(StateError):
        ppe_issues.return_asset(db, ACTOR, "ISS-1", "2027-02-02", "serviceable")


def test_issue_refusals(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db, expires_on="2027-03-01")
    with pytest.raises(StateError):  # expired at issue date
        ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-03-02")
    with pytest.raises(StateError):  # inspection due 2027-04-01, but expiry first
        ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-04-02")
    make_asset(db, "RESP-002", manufactured_on="2027-01-01")
    with pytest.raises(StateError):  # inspection overdue at issue
        ppe_issues.issue_asset(db, ACTOR, "ISS-2", "RESP-002", "W-1", "2027-04-02")
    with pytest.raises(StateError):  # before manufacture
        ppe_issues.issue_asset(db, ACTOR, "ISS-3", "RESP-002", "W-1", "2026-12-01")
    set_wearer_status(db, ACTOR, "W-2", "left")
    with pytest.raises(StateError):
        ppe_issues.issue_asset(db, ACTOR, "ISS-4", "RESP-002", "W-2", "2027-01-10")
    with pytest.raises(ValidationError):
        ppe_issues.issue_asset(
            db, ACTOR, "ISS-5", "RESP-002", "W-1", "2027-01-10", due_back_on="2027-01-01"
        )


def test_return_conditions_move_asset(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    for index, (condition, status) in enumerate(
        [("damaged", "quarantined"), ("contaminated", "quarantined"), ("expired", "retired")]
    ):
        code = f"RESP-00{index + 1}"
        make_asset(db, code)
        ppe_issues.issue_asset(db, ACTOR, f"ISS-{index}", code, "W-1", "2027-01-10")
        ppe_issues.return_asset(db, ACTOR, f"ISS-{index}", "2027-01-15", condition)
        assert ppe_assets.get_asset(db, code)["status"] == status
    with pytest.raises(ValidationError):
        ppe_issues.return_asset(db, ACTOR, "ISS-0", "2027-01-16", "fine")


def test_overdue_issues(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db)
    make_asset(db, "RESP-002")
    ppe_issues.issue_asset(
        db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10", due_back_on="2027-02-01"
    )
    ppe_issues.issue_asset(db, ACTOR, "ISS-2", "RESP-002", "W-2", "2027-01-10")
    overdue = ppe_issues.overdue_issues(db, "2027-02-11")
    assert [(row["code"], row["days_overdue"]) for row in overdue] == [("ISS-1", 10)]
    assert ppe_issues.overdue_issues(db, "2027-02-01") == []


def test_inspection_pass_moves_due_date(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db, expires_on="2027-05-01")
    inspection = ppe_inspections.record_inspection(
        db, ACTOR, "INSP-1", "RESP-001", "2027-03-15", "pass", inspector_code="INS-1"
    )
    # 90 days after 2027-03-15 is 2027-06-13, capped at expiry.
    assert inspection["next_due_on"] == "2027-05-01"
    asset = ppe_assets.get_asset(db, "RESP-001")
    assert asset["next_inspection_on"] == "2027-05-01"
    assert asset["status"] == "in_stock"


def test_inspection_fail_quarantines_and_blocks_release(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db)
    ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10")
    with pytest.raises(StateError):  # fail must name the defect
        ppe_inspections.record_inspection(db, ACTOR, "INSP-1", "RESP-001", "2027-02-01", "fail")
    ppe_inspections.record_inspection(
        db, ACTOR, "INSP-1", "RESP-001", "2027-02-01", "fail", defect="strap torn"
    )
    assert ppe_assets.get_asset(db, "RESP-001")["status"] == "quarantined"
    with pytest.raises(StateError):
        ppe_assets.set_asset_status(db, ACTOR, "RESP-001", "in_stock")
    ppe_inspections.record_inspection(db, ACTOR, "INSP-2", "RESP-001", "2027-02-05", "pass")
    asset = ppe_assets.get_asset(db, "RESP-001")
    assert asset["status"] == "in_stock"
    assert asset["next_inspection_on"] == "2027-05-06"


def test_inspection_repair_and_retired_refusal(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db)
    ppe_inspections.record_inspection(
        db, ACTOR, "INSP-1", "RESP-001", "2027-02-01", "repair", defect="valve"
    )
    assert ppe_assets.get_asset(db, "RESP-001")["status"] == "repair"
    ppe_assets.set_asset_status(db, ACTOR, "RESP-001", "retired")
    with pytest.raises(StateError):
        ppe_inspections.record_inspection(db, ACTOR, "INSP-2", "RESP-001", "2027-02-02", "pass")


def test_inspections_due_report(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db, manufactured_on="2027-01-01")  # due 2027-04-01
    make_asset(db, "RESP-002", manufactured_on="2027-03-01")  # due 2027-05-30
    due = ppe_inspections.inspections_due(db, "2027-04-11", 0)
    assert [(row["asset_code"], row["days_left"]) for row in due] == [("RESP-001", -10)]
    due = ppe_inspections.inspections_due(db, "2027-04-11", 60)
    assert [row["asset_code"] for row in due] == ["RESP-001", "RESP-002"]
    assert due[1]["days_left"] == 49


def test_fit_test_latest_decides(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    category = ppe_categories.get_category(db, "RESP")
    wearer_id = int(db.query_one("SELECT id FROM wearers WHERE code = 'W-1'")["id"])  # type: ignore[index]
    ppe_inspections.record_fit_test(
        db,
        ACTOR,
        "FIT-1",
        "W-1",
        "RESP",
        "2027-01-05",
        "2028-01-05",
        "pass",
        "quantitative",
        tester_code="INS-1",
    )
    assert ppe_inspections.valid_fit_test(db, wearer_id, int(category["id"]), "2027-06-01")
    assert not ppe_inspections.valid_fit_test(db, wearer_id, int(category["id"]), "2028-01-06")
    ppe_inspections.record_fit_test(
        db, ACTOR, "FIT-2", "W-1", "RESP", "2027-07-01", "2028-07-01", "fail", "quantitative"
    )
    assert not ppe_inspections.valid_fit_test(db, wearer_id, int(category["id"]), "2027-07-02")
    with pytest.raises(StateError):
        ppe_inspections.record_fit_test(
            db, ACTOR, "FIT-3", "W-1", "RESP", "2027-07-01", "2027-07-01", "pass", "qualitative"
        )
    with pytest.raises(ValidationError):
        ppe_inspections.record_fit_test(
            db, ACTOR, "FIT-4", "W-1", "RESP", "2027-07-01", "2028-07-01", "pass", "guess"
        )
    assert [row["code"] for row in ppe_inspections.list_fit_tests(db, "W-1")] == ["FIT-1", "FIT-2"]


def test_expiring_assets_report(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db, expires_on="2027-04-01")
    make_asset(db, "RESP-002", expires_on="2028-01-01")
    rows = ppe_assets.expiring_assets(db, "2027-04-11", 0)
    assert [(row["code"], row["days_left"]) for row in rows] == [("RESP-001", -10)]
    rows = ppe_assets.expiring_assets(db, "2027-04-11", 300)
    assert [row["code"] for row in rows] == ["RESP-001", "RESP-002"]


def test_asset_lost_closes_issue(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_asset(db)
    ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10")
    ppe_assets.set_asset_status(db, ACTOR, "RESP-001", "lost", note="not returned")
    assert ppe_issues.get_issue(db, "ISS-1")["status"] == "lost"
    assert ppe_issues.wearer_holdings(db, "W-1") == []
    with pytest.raises(StateError):  # issued -> in_stock is a return, not an edit
        make_asset(db, "RESP-002")
        ppe_issues.issue_asset(db, ACTOR, "ISS-2", "RESP-002", "W-1", "2027-01-10")
        ppe_assets.set_asset_status(db, ACTOR, "RESP-002", "in_stock")
