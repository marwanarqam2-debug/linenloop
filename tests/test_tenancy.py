"""Tenants, membership and isolation guards."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer, make_plant
from linenloop import tenancy, tenancy_isolation, tenancy_members
from linenloop.contracts import add_contract
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.sites import add_site
from linenloop.staff import add_staff
from linenloop.users import create_user


def seed_two_tenants(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme Linen")
    tenancy.add_tenant(db, ACTOR, "BETA", "Beta Laundry", kind="franchise")
    make_customer(db)
    make_customer(db, "GYM-01", "Gym Group")
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    make_plant(db)
    make_plant(db, "SOUTH", "South plant")


def test_add_and_get_tenant(db: Database) -> None:
    row = tenancy.add_tenant(
        db, ACTOR, "ACME", "Acme Linen", contact_email="ops@acme.example", notes="pilot"
    )
    assert row["code"] == "ACME"
    assert row["kind"] == "operator"
    assert row["status"] == "active"
    assert row["theme_code"] is None
    assert tenancy.get_tenant(db, "ACME")["contact_email"] == "ops@acme.example"


def test_add_tenant_rejects_duplicate_and_bad_input(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    with pytest.raises(ConflictError, match="already exists"):
        tenancy.add_tenant(db, ACTOR, "ACME", "Again")
    with pytest.raises(ValidationError):
        tenancy.add_tenant(db, ACTOR, "bad code!", "Bad")
    with pytest.raises(ValidationError):
        tenancy.add_tenant(db, ACTOR, "BETA", "Beta", kind="empire")
    with pytest.raises(ValidationError):
        tenancy.add_tenant(db, ACTOR, "BETA", "Beta", contact_email="not-an-email")
    with pytest.raises(ValidationError, match="actor is required"):
        tenancy.add_tenant(db, "  ", "BETA", "Beta")


def test_list_tenants_filters(db: Database) -> None:
    seed_two_tenants(db)
    tenancy.set_tenant_status(db, ACTOR, "BETA", "suspended")
    assert [row["code"] for row in tenancy.list_tenants(db)] == ["ACME", "BETA"]
    assert [row["code"] for row in tenancy.list_tenants(db, status="suspended")] == ["BETA"]
    assert [row["code"] for row in tenancy.list_tenants(db, kind="franchise")] == ["BETA"]
    with pytest.raises(ValidationError):
        tenancy.list_tenants(db, status="sleeping")


def test_update_tenant(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    row = tenancy.update_tenant(db, ACTOR, "ACME", name="Acme Group", notes="renamed")
    assert row["name"] == "Acme Group"
    assert row["notes"] == "renamed"
    with pytest.raises(StateError, match="nothing to update"):
        tenancy.update_tenant(db, ACTOR, "ACME")


def test_tenant_status_transitions(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    assert tenancy.set_tenant_status(db, ACTOR, "ACME", "suspended")["status"] == "suspended"
    assert tenancy.set_tenant_status(db, ACTOR, "ACME", "active")["status"] == "active"
    with pytest.raises(StateError, match="already active"):
        tenancy.set_tenant_status(db, ACTOR, "ACME", "active")
    tenancy.set_tenant_status(db, ACTOR, "ACME", "closed")
    with pytest.raises(StateError, match="cannot move from closed"):
        tenancy.set_tenant_status(db, ACTOR, "ACME", "active")
    with pytest.raises(StateError, match="is closed"):
        tenancy.update_tenant(db, ACTOR, "ACME", name="Zombie")


def test_close_refuses_while_members_remain(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    with pytest.raises(ConflictError, match="1 members"):
        tenancy.set_tenant_status(db, ACTOR, "ACME", "closed")
    tenancy_members.unassign_entity(db, ACTOR, "customer", "HTL-01")
    assert tenancy.set_tenant_status(db, ACTOR, "ACME", "closed")["status"] == "closed"


def test_assign_customer_and_owner_lookup(db: Database) -> None:
    seed_two_tenants(db)
    result = tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01", note="pilot")
    assert result == {
        "tenant_code": "ACME",
        "entity_kind": "customer",
        "entity_ref": "HTL-01",
        "related_violations": [],
    }
    assert tenancy_members.tenant_of(db, "customer", "HTL-01") == "ACME"
    assert tenancy_members.tenant_of(db, "customer", "GYM-01") is None
    members = tenancy_members.list_members(db, tenant_code="ACME")
    assert [(m["entity_kind"], m["entity_ref"], m["note"]) for m in members] == [
        ("customer", "HTL-01", "pilot")
    ]


def test_assign_refuses_duplicates_and_missing(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    with pytest.raises(ConflictError, match="already assigned to tenant ACME"):
        tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    with pytest.raises(ConflictError, match="belongs to tenant ACME"):
        tenancy_members.assign_entity(db, ACTOR, "BETA", "customer", "HTL-01")
    with pytest.raises(NotFoundError, match="no such customer: NOPE"):
        tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "NOPE")
    with pytest.raises(ValidationError, match="entity kind"):
        tenancy_members.assign_entity(db, ACTOR, "ACME", "vehicle", "VAN-1")


def test_assign_site_uses_customer_qualified_ref(db: Database) -> None:
    seed_two_tenants(db)
    result = tenancy_members.assign_entity(db, ACTOR, "ACME", "site", "HTL-01/north")
    assert result["entity_ref"] == "HTL-01/north"
    with pytest.raises(ValidationError, match=r"CUSTOMER/site"):
        tenancy_members.assign_entity(db, ACTOR, "ACME", "site", "north")
    with pytest.raises(NotFoundError, match="no such site"):
        tenancy_members.assign_entity(db, ACTOR, "ACME", "site", "HTL-01/south")


def test_assign_to_suspended_tenant_refused(db: Database) -> None:
    seed_two_tenants(db)
    tenancy.set_tenant_status(db, ACTOR, "BETA", "suspended")
    with pytest.raises(StateError, match="only active tenants"):
        tenancy_members.assign_entity(db, ACTOR, "BETA", "customer", "GYM-01")


def test_assign_warns_about_related_crossing(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    result = tenancy_members.assign_entity(db, ACTOR, "BETA", "site", "HTL-01/north")
    assert result["related_violations"] == [
        {
            "relation": "site of customer",
            "other_kind": "customer",
            "other_ref": "HTL-01",
            "other_tenant": "ACME",
        }
    ]


def test_assign_strict_refuses_crossing_and_rolls_back(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    with pytest.raises(ConflictError, match="would cross tenants"):
        tenancy_members.assign_entity(db, ACTOR, "BETA", "site", "HTL-01/north", strict=True)
    assert tenancy_members.tenant_of(db, "site", "HTL-01/north") is None


def test_reassign_moves_and_audits(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "plant", "NORTH")
    result = tenancy_members.reassign_entity(db, ACTOR, "BETA", "plant", "NORTH")
    assert result["previous_tenant"] == "ACME"
    assert tenancy_members.tenant_of(db, "plant", "NORTH") == "BETA"
    audit = db.query_one(
        "SELECT detail FROM audit_log WHERE action = 'tenant.reassign' ORDER BY id DESC"
    )
    assert audit is not None and '"from": "ACME"' in str(audit["detail"])
    with pytest.raises(ConflictError, match="already belongs"):
        tenancy_members.reassign_entity(db, ACTOR, "BETA", "plant", "NORTH")
    with pytest.raises(NotFoundError, match="not assigned"):
        tenancy_members.reassign_entity(db, ACTOR, "BETA", "plant", "SOUTH")


def test_unassign(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    result = tenancy_members.unassign_entity(db, ACTOR, "customer", "HTL-01")
    assert result["unassigned"] is True
    assert tenancy_members.tenant_of(db, "customer", "HTL-01") is None
    with pytest.raises(NotFoundError):
        tenancy_members.unassign_entity(db, ACTOR, "customer", "HTL-01")


def test_isolation_report_clean_and_coverage(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "ACME", "site", "HTL-01/north")
    report = tenancy_isolation.isolation_report(db)
    assert report["ok"] is True
    assert report["violation_count"] == 0
    assert report["assigned"] == 2
    assert report["unassigned"] == {
        "customer": 1,
        "site": 0,
        "plant": 2,
        "user": 0,
        "staff": 0,
        "contract": 0,
    }
    assert report["unassigned_total"] == 3


def test_isolation_report_flags_contract_crossing(db: Database) -> None:
    seed_two_tenants(db)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", site_code="north", plant_code="NORTH")
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "BETA", "plant", "NORTH")
    report = tenancy_isolation.isolation_report(db)
    # The contract itself is unassigned; the crossing is customer/plant
    # only via the contract's references once the contract is assigned.
    assert report["ok"] is True
    tenancy_members.assign_entity(db, ACTOR, "ACME", "contract", "C-1")
    report = tenancy_isolation.isolation_report(db)
    assert report["ok"] is False
    assert report["violation_count"] == 1
    violation = report["violations"][0]
    assert violation["relation"] == "contract served by plant"
    assert violation["from_ref"] == "C-1"
    assert violation["from_tenant"] == "ACME"
    assert violation["to_tenant"] == "BETA"
    # Tenant-scoped view: BETA sees it, an unrelated tenant would not.
    assert tenancy_isolation.isolation_report(db, "BETA")["violation_count"] == 1


def test_isolation_flags_staff_plant_and_user_staff(db: Database) -> None:
    seed_two_tenants(db)
    add_staff(db, ACTOR, "WSH-1", "Wren", "washer_operator", plant_code="NORTH")
    create_user(db, ACTOR, "wren", "Wren", staff_code="WSH-1")
    tenancy_members.assign_entity(db, ACTOR, "ACME", "plant", "NORTH")
    tenancy_members.assign_entity(db, ACTOR, "BETA", "staff", "WSH-1")
    tenancy_members.assign_entity(db, ACTOR, "ACME", "user", "wren")
    report = tenancy_isolation.isolation_report(db)
    relations = sorted(v["relation"] for v in report["violations"])
    assert relations == ["staff at plant", "user linked to staff"]


def test_isolation_orphan_member(db: Database) -> None:
    seed_two_tenants(db)
    # Raw insert: the domain refuses members naming missing entities,
    # so an orphan can only arrive by import or direct edit.
    tenant = tenancy.get_tenant(db, "ACME")
    db.execute(
        "INSERT INTO tenant_members (tenant_id, entity_kind, entity_ref, assigned_by,"
        " assigned_at) VALUES (?, 'customer', 'GONE-1', 'sam', '2027-01-01T00:00:00+00:00')",
        (tenant["id"],),
    )
    report = tenancy_isolation.isolation_report(db)
    assert report["ok"] is False
    assert report["orphan_members"] == [
        {"entity_kind": "customer", "entity_ref": "GONE-1", "tenant_code": "ACME"}
    ]


def test_unassigned_entities_worklist(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    rows = tenancy_isolation.unassigned_entities(db, kind="customer")
    assert rows == [{"entity_kind": "customer", "entity_ref": "GYM-01"}]
    assert len(tenancy_isolation.unassigned_entities(db)) == 4


def test_check_pair_and_guards(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "BETA", "plant", "NORTH")
    crossed = tenancy_isolation.check_pair(db, "customer", "HTL-01", "plant", "NORTH")
    assert crossed["crossed"] is True
    assert crossed["ok"] is False
    assert crossed["tenant_a"] == "ACME"
    with pytest.raises(ConflictError, match="belongs to tenant ACME"):
        tenancy_isolation.require_same_tenant(db, "customer", "HTL-01", "plant", "NORTH")
    # Unassigned on one side is not a crossing.
    tenancy_isolation.require_same_tenant(db, "customer", "HTL-01", "plant", "SOUTH")
    same = tenancy_isolation.check_pair(db, "customer", "HTL-01", "customer", "HTL-01")
    assert same["same_tenant"] is True


def test_assert_tenant_access(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_isolation.assert_tenant_access(db, "ACME", "customer", "HTL-01")
    with pytest.raises(ConflictError, match="belongs to tenant ACME, not BETA"):
        tenancy_isolation.assert_tenant_access(db, "BETA", "customer", "HTL-01")
    with pytest.raises(ConflictError, match="not assigned to any tenant"):
        tenancy_isolation.assert_tenant_access(db, "ACME", "customer", "GYM-01")
    tenancy_isolation.assert_tenant_access(db, "ACME", "customer", "GYM-01", allow_unassigned=True)
    with pytest.raises(NotFoundError):
        tenancy_isolation.assert_tenant_access(db, "NOPE", "customer", "HTL-01")


def test_tenant_summary_and_overview(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "ACME", "site", "HTL-01/north")
    summary = tenancy.tenant_summary(db, "ACME")
    assert summary["members"] == {"customer": 1, "site": 1}
    assert summary["member_total"] == 2
    assert summary["theme_code"] == ""
    overview = tenancy.tenancy_overview(db)
    assert overview == {
        "tenants": 2,
        "tenants_by_status": {"active": 2},
        "members": 2,
        "members_by_kind": {"customer": 1, "site": 1},
    }


def test_contract_creation_refuses_cross_tenant_plant(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "BETA", "plant", "NORTH")
    with pytest.raises(ConflictError, match="belongs to tenant"):
        add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", plant_code="NORTH")
    # Unassigned customer stays linkable: gradual adoption.
    contract = add_contract(db, ACTOR, "C-2", "GYM-01", "2027-01-01", plant_code="NORTH")
    assert contract["code"] == "C-2"


def test_contract_creation_refuses_cross_tenant_site(db: Database) -> None:
    seed_two_tenants(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "BETA", "site", "HTL-01/north")
    with pytest.raises(ConflictError, match="belongs to tenant"):
        add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", site_code="north")
