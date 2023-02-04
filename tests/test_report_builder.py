"""Saved report definitions: create, version, clone, retire, delete."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import report_builder as rb
from linenloop import report_schedule as rs
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError

GROUPED = {
    "group_by": ["kind"],
    "measures": [{"column": "id", "agg": "count", "alias": "customers"}],
}


def test_create_get_list(db: Database) -> None:
    created = rb.create_report_definition(
        db, ACTOR, "CUST-BY-KIND", "Customers by kind", "customers", GROUPED
    )
    assert created["code"] == "CUST-BY-KIND"
    assert created["owner"] == ACTOR
    assert created["status"] == "active"
    assert created["version"] == 1
    assert created["definition"]["limit"] == 500
    assert created["definition"]["group_by"] == ["kind"]
    fetched = rb.get_report_definition(db, "CUST-BY-KIND")
    assert fetched["definition"] == created["definition"]
    rb.create_report_definition(db, ACTOR, "ITEMS", "Items", "items", {}, owner="pat")
    assert [row["code"] for row in rb.list_report_definitions(db)] == [
        "CUST-BY-KIND",
        "ITEMS",
    ]
    assert [row["code"] for row in rb.list_report_definitions(db, dataset="items")] == ["ITEMS"]
    assert [row["code"] for row in rb.list_report_definitions(db, owner="pat")] == ["ITEMS"]
    audit = db.query_one(
        "SELECT action FROM audit_log WHERE entity = 'report_definition' ORDER BY id"
    )
    assert audit is not None and audit["action"] == "reportdef.create"


def test_create_refuses_duplicates_and_bad_definitions(db: Database) -> None:
    rb.create_report_definition(db, ACTOR, "R-1", "One", "customers", {})
    with pytest.raises(ConflictError, match="already exists"):
        rb.create_report_definition(db, ACTOR, "R-1", "Again", "customers", {})
    with pytest.raises(ValidationError, match="dataset must be one of"):
        rb.create_report_definition(db, ACTOR, "R-2", "Bad", "payroll", {})
    with pytest.raises(ValidationError, match="is not a column"):
        rb.create_report_definition(
            db,
            ACTOR,
            "R-3",
            "Bad",
            "customers",
            {"filters": [{"column": "x; DROP TABLE customers", "op": "eq", "value": 1}]},
        )
    with pytest.raises(ValidationError, match="measure sum needs"):
        rb.create_report_definition(
            db,
            ACTOR,
            "R-4",
            "Bad",
            "customers",
            {"measures": [{"column": "name", "agg": "sum", "alias": "x"}]},
        )
    with pytest.raises(NotFoundError, match="no such report definition"):
        rb.get_report_definition(db, "NOPE")


def test_update_bumps_version_and_validates(db: Database) -> None:
    rb.create_report_definition(db, ACTOR, "R-1", "One", "customers", GROUPED)
    updated = rb.update_report_definition(
        db,
        ACTOR,
        "R-1",
        definition={
            "group_by": ["status"],
            "measures": [{"column": "id", "agg": "count", "alias": "n"}],
        },
        name="By status",
    )
    assert updated["version"] == 2
    assert updated["name"] == "By status"
    assert updated["definition"]["group_by"] == ["status"]
    renamed = rb.update_report_definition(db, ACTOR, "R-1", name="Renamed")
    assert renamed["version"] == 3
    assert renamed["definition"]["group_by"] == ["status"]
    with pytest.raises(ValidationError, match="nothing to update"):
        rb.update_report_definition(db, ACTOR, "R-1")
    with pytest.raises(ValidationError, match="is not a column"):
        rb.update_report_definition(
            db, ACTOR, "R-1", definition={"sort": [{"column": "salary", "dir": "asc"}]}
        )
    assert rb.get_report_definition(db, "R-1")["version"] == 3


def test_clone_copies_and_reowns(db: Database) -> None:
    rb.create_report_definition(db, ACTOR, "R-1", "One", "customers", GROUPED)
    cloned = rb.clone_report_definition(db, "pat", "R-1", "R-2")
    assert cloned["name"] == "One (copy)"
    assert cloned["owner"] == "pat"
    assert cloned["version"] == 1
    assert cloned["definition"] == rb.get_report_definition(db, "R-1")["definition"]
    named = rb.clone_report_definition(db, ACTOR, "R-1", "R-3", name="Three")
    assert named["name"] == "Three"
    with pytest.raises(ConflictError, match="already exists"):
        rb.clone_report_definition(db, ACTOR, "R-1", "R-2")


def test_retire_guards_and_clone_revives(db: Database) -> None:
    rb.create_report_definition(db, ACTOR, "R-1", "One", "customers", GROUPED)
    rs.create_schedule(db, ACTOR, "S-1", "R-1", "daily", hour=6, now="2027-01-01T00:00:00")
    with pytest.raises(ConflictError, match="active schedule"):
        rb.retire_report_definition(db, ACTOR, "R-1")
    rs.set_schedule_status(db, ACTOR, "S-1", "paused")
    retired = rb.retire_report_definition(db, ACTOR, "R-1")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        rb.retire_report_definition(db, ACTOR, "R-1")
    with pytest.raises(StateError, match="cannot be edited"):
        rb.update_report_definition(db, ACTOR, "R-1", name="Nope")
    revived = rb.clone_report_definition(db, ACTOR, "R-1", "R-2")
    assert revived["status"] == "active"


def test_delete_only_when_unreferenced(db: Database) -> None:
    rb.create_report_definition(db, ACTOR, "R-1", "One", "customers", GROUPED)
    rb.create_report_definition(db, ACTOR, "R-2", "Two", "customers", GROUPED)
    rs.create_schedule(db, ACTOR, "S-1", "R-2", "daily", hour=6, now="2027-01-01T00:00:00")
    with pytest.raises(ConflictError, match="retire it instead"):
        rb.delete_report_definition(db, ACTOR, "R-2")
    assert rb.delete_report_definition(db, ACTOR, "R-1") == {
        "code": "R-1",
        "deleted": True,
    }
    with pytest.raises(NotFoundError):
        rb.get_report_definition(db, "R-1")
    assert [row["code"] for row in rb.list_report_definitions(db, status="active")] == ["R-2"]
