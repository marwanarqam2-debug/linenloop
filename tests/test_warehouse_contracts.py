"""Data contracts: compatibility classification and SLA breaches."""

from __future__ import annotations

import hashlib

import pytest

from conftest import ACTOR
from linenloop import warehouse_compatibility, warehouse_contracts, warehouse_sla
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from warehouse_seed import SECOND, warehouse_world

BASE_COLUMNS = (
    ("customer_code", "text", False, True),
    ("kind", "text", True, False),
    ("credit_limit_cents", "cents", True, False),
)


def draft_version(
    db: Database,
    code: str,
    major: int,
    minor: int,
    columns: tuple[tuple[str, str, bool, bool], ...],
) -> None:
    warehouse_contracts.add_contract_version(db, ACTOR, code, "CON-1", major, minor)
    for name, kind, nullable, is_key in columns:
        warehouse_contracts.add_contract_column(
            db, ACTOR, code, name, kind, nullable=nullable, is_key=is_key
        )


def test_initial_publish_fingerprint_and_activation(db: Database) -> None:
    warehouse_world(db)
    version = warehouse_contracts.version_detail(db, "VER-1")
    assert version["compatibility"] == "initial"
    canonical = (
        "customer_code:text:notnull:key\nkind:text:null:-\ncredit_limit_cents:cents:null:-\n"
    )
    assert version["fingerprint"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert warehouse_contracts.get_contract(db, "CON-1")["status"] == "active"


def test_compatible_minor_publish(db: Database) -> None:
    warehouse_world(db)
    columns = (*BASE_COLUMNS, ("payment_terms_days", "integer", True, False))
    # Widening cents -> integer is also non-breaking.
    columns = tuple(
        (name, "integer" if name == "credit_limit_cents" else kind, nullable, is_key)
        for name, kind, nullable, is_key in columns
    )
    draft_version(db, "VER-1-1", 1, 1, columns)
    check = warehouse_compatibility.check_compatibility(db, "VER-1-1")
    assert check["compatibility"] == "compatible"
    assert check["breaking_count"] == 0 and check["nonbreaking_count"] == 2
    kinds = {(c["column_name"], c["change_kind"]) for c in check["changes"]}
    assert kinds == {
        ("payment_terms_days", "column_added"),
        ("credit_limit_cents", "type_changed"),
    }
    with pytest.raises(ConflictError, match="second person"):
        warehouse_compatibility.publish_version(db, ACTOR, "VER-1-1", "2027-03-01")
    published = warehouse_compatibility.publish_version(db, SECOND, "VER-1-1", "2027-03-01")
    assert published["status"] == "published"
    assert warehouse_contracts.get_version(db, "VER-1")["status"] == "superseded"
    # No breach: a compatible publish against an active contract is quiet.
    assert warehouse_sla.list_breaches(db) == []


def test_breaking_changes_demand_new_major(db: Database) -> None:
    warehouse_world(db)
    # Removed column + tightened nullability: two breaking changes.
    columns = (
        ("customer_code", "text", False, True),
        ("kind", "text", False, False),
    )
    draft_version(db, "VER-1-1", 1, 1, columns)
    check = warehouse_compatibility.check_compatibility(db, "VER-1-1")
    assert check["compatibility"] == "breaking"
    assert check["breaking_count"] == 2 and check["nonbreaking_count"] == 0
    with pytest.raises(ValidationError, match="new major"):
        warehouse_compatibility.publish_version(db, SECOND, "VER-1-1", "2027-03-01")
    draft_version(db, "VER-2", 2, 0, columns)
    published = warehouse_compatibility.publish_version(db, SECOND, "VER-2", "2027-03-01")
    assert published["compatibility"] == "breaking"
    # Breaking against an active contract opens a compatibility breach.
    breaches = warehouse_sla.list_breaches(db, kind="compatibility")
    assert len(breaches) == 1
    assert breaches[0]["observed_value"] == 2 and breaches[0]["threshold_value"] == 0
    assert breaches[0]["status"] == "open"


@pytest.mark.parametrize(
    ("columns", "breaking"),
    [
        # Adding a non-nullable column breaks consumers.
        ((*BASE_COLUMNS, ("region", "text", False, False)), 1),
        # Narrowing text -> integer breaks.
        (
            (
                ("customer_code", "text", False, True),
                ("kind", "integer", True, False),
                ("credit_limit_cents", "cents", True, False),
            ),
            1,
        ),
        # Changing the key set breaks.
        (
            (
                ("customer_code", "text", False, True),
                ("kind", "text", False, True),
                ("credit_limit_cents", "cents", True, False),
            ),
            2,  # key change plus the nullability tightening it required
        ),
        # Relaxing nullability does not break.
        (
            (
                ("customer_code", "text", True, False),
                ("kind", "text", True, False),
                ("credit_limit_cents", "cents", True, False),
                ("id", "integer", False, True),
            ),
            2,  # key left customer_code; non-nullable id added
        ),
    ],
)
def test_compatibility_classification_cases(
    db: Database, columns: tuple[tuple[str, str, bool, bool], ...], breaking: int
) -> None:
    warehouse_world(db)
    draft_version(db, "VER-X", 9, 0, columns)
    check = warehouse_compatibility.check_compatibility(db, "VER-X")
    assert check["breaking_count"] == breaking
    assert check["compatibility"] == "breaking"


def test_sla_pass_and_breach_exact_values(db: Database) -> None:
    warehouse_world(db)
    passed = warehouse_sla.evaluate_contract(
        db, ACTOR, "CON-1", "2027-02-10T08:00", "2027-02-10T06:30", 1000, 995
    )
    assert passed["verdict"] == "pass"
    assert passed["freshness_hours"] == 1
    assert passed["completeness_bps"] == 9950
    assert passed["breaches"] == []
    breached = warehouse_sla.evaluate_contract(
        db, ACTOR, "CON-1", "2027-02-12T08:00", "2027-02-10T06:00", 1000, 900
    )
    assert breached["verdict"] == "breach"
    assert breached["freshness_hours"] == 50
    assert breached["completeness_bps"] == 9000
    assert breached["breach_count"] == 2
    assert [b["kind"] for b in breached["breaches"]] == ["freshness", "completeness"]
    checks = warehouse_sla.list_checks(db, "CON-1")
    assert [check["verdict"] for check in checks] == ["pass", "breach"]
    # Over-delivery caps completeness at 10000 bps.
    over = warehouse_sla.evaluate_contract(
        db, ACTOR, "CON-1", "2027-02-12T09:00", "2027-02-12T08:00", 100, 140
    )
    assert over["completeness_bps"] == 10000 and over["verdict"] == "pass"


def test_breach_lifecycle_second_person(db: Database) -> None:
    warehouse_world(db)
    result = warehouse_sla.evaluate_contract(
        db, ACTOR, "CON-1", "2027-02-12T08:00", "2027-02-10T06:00", 1000, 1000
    )
    code = result["breaches"][0]["code"]
    acknowledged = warehouse_sla.move_breach(db, "bi-lead", code, "acknowledged")
    assert acknowledged["acknowledged_by"] == "bi-lead"
    with pytest.raises(ConflictError, match="second person"):
        warehouse_sla.move_breach(db, ACTOR, code, "resolved", on="2027-02-13")
    with pytest.raises(ValidationError, match="before it was detected"):
        warehouse_sla.move_breach(db, SECOND, code, "resolved", on="2027-02-01")
    resolved = warehouse_sla.move_breach(db, SECOND, code, "resolved", on="2027-02-13")
    assert resolved["status"] == "resolved" and resolved["resolved_by"] == SECOND
    with pytest.raises(StateError, match="cannot move"):
        warehouse_sla.move_breach(db, SECOND, code, "open")


def test_contract_guards(db: Database) -> None:
    warehouse_world(db)
    with pytest.raises(ValidationError, match="distinct producer and consumer"):
        warehouse_contracts.add_contract(
            db, ACTOR, "CON-X", "Self", "OPS", "ops", "customers", 24, 9900, "DATA-TEAM"
        )
    warehouse_contracts.add_contract(
        db,
        ACTOR,
        "CON-Y",
        "Draft only",
        "OPS",
        "FINANCE",
        "customers",
        24,
        9900,
        "DATA-TEAM",
    )
    with pytest.raises(StateError, match="no published schema"):
        warehouse_contracts.set_contract_status(db, ACTOR, "CON-Y", "active")
    with pytest.raises(StateError, match="only an active contract"):
        warehouse_sla.evaluate_contract(
            db, ACTOR, "CON-Y", "2027-02-10T08:00", "2027-02-10T06:00", 10, 10
        )
    with pytest.raises(ValidationError, match="key column"):
        warehouse_contracts.add_contract_version(db, ACTOR, "VER-Y", "CON-Y", 1, 0)
        warehouse_contracts.add_contract_column(
            db, ACTOR, "VER-Y", "note", "text", nullable=True, is_key=True
        )
