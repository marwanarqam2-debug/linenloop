"""Portal accounts, site grants and ordering rules: exact outcomes."""

from __future__ import annotations

import pytest

from linenloop import portal_accounts, portal_rules
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from portal_seed import ACTOR, account, accounts, hotel, portal_world, rule


def test_account_lifecycle_and_terminal_close(db: Database) -> None:
    hotel(db)
    created = portal_accounts.add_account(
        db,
        ACTOR,
        "NEW-1",
        "HTL-01",
        "Nia",
        "nia@harbour.example",
        "orderer",
        site_code="north",
        on="2027-01-04",
    )
    assert created["status"] == "invited"
    assert created["customer_code"] == "HTL-01"
    assert created["site_code"] == "north"
    assert created["grants"] == []
    with pytest.raises(StateError) as exc:
        portal_accounts.set_account_status(db, ACTOR, "NEW-1", "suspended")
    assert exc.value.code == "state"
    assert exc.value.exit_status == 2
    active = portal_accounts.set_account_status(db, ACTOR, "NEW-1", "active", on="2027-01-05")
    assert active["status"] == "active"
    assert active["status_changed_on"] == "2027-01-05"
    portal_accounts.set_account_status(db, ACTOR, "NEW-1", "suspended")
    portal_accounts.set_account_status(db, ACTOR, "NEW-1", "active")
    closed = portal_accounts.set_account_status(db, ACTOR, "NEW-1", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="cannot move from closed to active"):
        portal_accounts.set_account_status(db, ACTOR, "NEW-1", "active")
    # Closing frees the email for a fresh account.
    again = portal_accounts.add_account(
        db, ACTOR, "NEW-2", "HTL-01", "Nia", "nia@harbour.example", "viewer"
    )
    assert again["code"] == "NEW-2"


def test_account_validation_and_duplicates(db: Database) -> None:
    hotel(db)
    accounts(db)
    with pytest.raises(ConflictError, match="already has portal account ORD-1"):
        portal_accounts.add_account(
            db, ACTOR, "ORD-9", "HTL-01", "Copy", "ord-1@harbour.example", "orderer"
        )
    with pytest.raises(ConflictError, match="code already exists: ORD-1"):
        portal_accounts.add_account(
            db, ACTOR, "ORD-1", "HTL-01", "Copy", "other@harbour.example", "orderer"
        )
    with pytest.raises(ValidationError, match="role must be one of"):
        portal_accounts.add_account(
            db, ACTOR, "X-1", "HTL-01", "X", "x@harbour.example", "superuser"
        )
    with pytest.raises(ValidationError, match="not a valid email"):
        portal_accounts.add_account(db, ACTOR, "X-1", "HTL-01", "X", "nope", "viewer")
    with pytest.raises(NotFoundError) as exc:
        portal_accounts.get_account(db, "NOPE")
    assert exc.value.code == "not_found"
    listed = portal_accounts.list_accounts(db, "HTL-01", status="active", role="orderer")
    assert [row["code"] for row in listed] == ["ORD-1", "ORD-2"]


def test_site_grants_scope_and_role_cap(db: Database) -> None:
    hotel(db)
    accounts(db)
    # Home site scopes ORD-1 to north; customer-wide APP-1 reaches both.
    assert portal_accounts.account_access(db, "ORD-1", "north")["access"] == "order"
    assert portal_accounts.account_access(db, "ORD-1", "south")["access"] is None
    assert portal_accounts.account_access(db, "APP-1", "south")["access"] == "approve"
    assert portal_accounts.account_access(db, "VIEW-1", "north")["access"] == "view"
    # A grant replaces home-site scope entirely.
    granted = portal_accounts.grant_site(db, ACTOR, "ORD-1", "south", "view")
    assert granted["grants"] == [{"site_code": "south", "access": "view", "status": "active"}]
    assert portal_accounts.account_access(db, "ORD-1", "north")["access"] is None
    assert portal_accounts.account_access(db, "ORD-1", "south")["access"] == "view"
    with pytest.raises(ConflictError, match="already has view access"):
        portal_accounts.grant_site(db, ACTOR, "ORD-1", "south", "view")
    # Raising the grant is capped by the orderer role.
    portal_accounts.grant_site(db, ACTOR, "ORD-1", "south", "approve")
    assert portal_accounts.account_access(db, "ORD-1", "south")["access"] == "order"
    portal_accounts.revoke_site(db, ACTOR, "ORD-1", "south", "2027-02-01")
    assert portal_accounts.account_access(db, "ORD-1", "north")["access"] == "order"
    with pytest.raises(StateError, match="no live grant"):
        portal_accounts.revoke_site(db, ACTOR, "ORD-1", "south", "2027-02-02")
    # Re-granting reactivates the same row.
    portal_accounts.grant_site(db, ACTOR, "ORD-1", "south", "order")
    rows = db.query("SELECT COUNT(*) AS n FROM portal_site_grants")
    assert rows[0]["n"] == 1


def test_rule_creation_bounds_and_overlap(db: Database) -> None:
    hotel(db)
    rule(db)
    created = portal_rules.get_rule(db, "RULE-1")
    assert created["order_weekdays"] == "mon,tue,wed,thu,fri"
    assert created["lead_days"] == 2
    assert created["lines"] == []
    with pytest.raises(ConflictError, match="RULE-1 already covers this scope"):
        portal_rules.add_rule(
            db,
            ACTOR,
            "RULE-2",
            "HTL-01",
            "mon",
            "06:00",
            "18:00",
            "14:00",
            1,
            1,
            100,
            1,
            50,
            "2027-06-01",
        )
    # A site-scoped rule is a different scope and may overlap in time.
    portal_rules.add_rule(
        db,
        ACTOR,
        "RULE-N",
        "HTL-01",
        "mon,wed,fri",
        "07:00",
        "12:00",
        "10:00",
        1,
        5,
        200,
        5,
        100,
        "2027-01-01",
        site_code="north",
    )
    with pytest.raises(ValidationError, match="cut-off time must fall inside"):
        portal_rules.add_rule(
            db,
            ACTOR,
            "RULE-X",
            "HTL-01",
            "mon",
            "06:00",
            "12:00",
            "13:00",
            1,
            1,
            100,
            1,
            50,
            "2028-01-01",
            site_code="south",
        )
    with pytest.raises(ValidationError, match="minimum total pieces exceeds"):
        portal_rules.add_rule(
            db,
            ACTOR,
            "RULE-X",
            "HTL-01",
            "mon",
            "06:00",
            "12:00",
            "10:00",
            1,
            100,
            50,
            1,
            50,
            "2028-01-01",
            site_code="south",
        )
    with pytest.raises(ValidationError, match="pack multiple exceeds"):
        portal_rules.add_rule(
            db,
            ACTOR,
            "RULE-X",
            "HTL-01",
            "mon",
            "06:00",
            "12:00",
            "10:00",
            1,
            1,
            100,
            1,
            4,
            "2028-01-01",
            site_code="south",
            pack_multiple=5,
        )
    with pytest.raises(ValidationError, match="whole pieces"):
        portal_rules.add_rule(
            db,
            ACTOR,
            "RULE-X",
            "HTL-01",
            "mon",
            "06:00",
            "12:00",
            "10:00",
            1,
            1,
            100,
            1,
            50.0,
            "2028-01-01",
            site_code="south",  # type: ignore[arg-type]
        )


def test_rule_resolution_specificity_and_retire(db: Database) -> None:
    portal_world(db)
    portal_rules.add_rule(
        db,
        ACTOR,
        "RULE-N",
        "HTL-01",
        "mon,wed,fri",
        "07:00",
        "12:00",
        "10:00",
        1,
        5,
        200,
        5,
        100,
        "2027-01-01",
        site_code="north",
    )
    portal_rules.add_rule(
        db,
        ACTOR,
        "RULE-C",
        "HTL-01",
        "mon,wed,fri",
        "07:00",
        "12:00",
        "10:00",
        1,
        5,
        200,
        5,
        100,
        "2027-01-01",
        contract_code="C-1",
    )
    from datetime import date

    customer_id = int(db.query_one("SELECT id FROM customers WHERE code = 'HTL-01'")["id"])  # type: ignore[index]
    north_id = int(db.query_one("SELECT id FROM customer_sites WHERE code = 'north'")["id"])  # type: ignore[index]
    contract_id = int(db.query_one("SELECT id FROM contracts WHERE code = 'C-1'")["id"])  # type: ignore[index]
    resolved = portal_rules.resolve_rule(db, customer_id, north_id, contract_id, date(2027, 2, 1))
    assert resolved["code"] == "RULE-C"
    portal_rules.retire_rule(db, ACTOR, "RULE-C")
    resolved = portal_rules.resolve_rule(db, customer_id, north_id, contract_id, date(2027, 2, 1))
    assert resolved["code"] == "RULE-N"
    with pytest.raises(StateError, match="is already retired"):
        portal_rules.retire_rule(db, ACTOR, "RULE-C")
    with pytest.raises(StateError, match="no portal ordering rule in force"):
        portal_rules.resolve_rule(db, customer_id, north_id, contract_id, date(2026, 1, 1))


def test_rule_lines_override_bounds(db: Database) -> None:
    portal_world(db)
    updated = portal_rules.set_rule_line(
        db, ACTOR, "RULE-1", "SHT-Q", 10, 120, pack_multiple=10, par_override=80
    )
    assert updated["lines"] == [
        {
            "item_code": "SHT-Q",
            "min_qty": 10,
            "max_qty": 120,
            "pack_multiple": 10,
            "par_override": 80,
        }
    ]
    with pytest.raises(ValidationError, match="exceeds the rule maximum total"):
        portal_rules.set_rule_line(db, ACTOR, "RULE-1", "TWL-B", 5, 600)
    portal_rules.retire_rule(db, ACTOR, "RULE-1")
    with pytest.raises(StateError, match="is retired"):
        portal_rules.set_rule_line(db, ACTOR, "RULE-1", "TWL-B", 5, 100)
    account(db, "LATE-1", "viewer", activate=False)
    with pytest.raises(StateError, match="not active"):
        portal_accounts.account_access(db, "LATE-1", "north")
