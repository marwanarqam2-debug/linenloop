"""Shared record plumbing: list_select and its identifier guards."""

from __future__ import annotations

import pytest
from tests.conftest import make_customer

from linenloop import records
from linenloop.db import Database, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError

_SELECT = "SELECT c.code, c.status FROM customers c"


def _seed(db: Database) -> None:
    make_customer(db, "HTL-02", "Beta")
    make_customer(db, "HTL-01", "Alpha")
    make_customer(db, "HTL-03", "Gamma")


def test_list_select_orders_and_limits(db: Database) -> None:
    _seed(db)
    rows = records.list_select(db, _SELECT, "c.code", 2)
    assert [row["code"] for row in rows] == ["HTL-01", "HTL-02"]
    rows = records.list_select(db, _SELECT, "c.code DESC", 500)
    assert [row["code"] for row in rows] == ["HTL-03", "HTL-02", "HTL-01"]


def test_list_select_optional_filters(db: Database) -> None:
    _seed(db)
    rows = records.list_select(db, _SELECT, "c.code", 500, ("c.code", None))
    assert len(rows) == 3
    rows = records.list_select(db, _SELECT, "c.code", 500, ("c.code", "HTL-02"))
    assert [row["code"] for row in rows] == ["HTL-02"]
    rows = records.list_select(db, _SELECT, "c.code", 500, ("c.code", "NOPE-1"))
    assert rows == []


@pytest.mark.parametrize(
    "order_by",
    ["c.code; DROP TABLE customers", "c.code SIDEWAYS", "a.b.c", "", "c.code,,c.status"],
)
def test_list_select_refuses_bad_order_terms(db: Database, order_by: str) -> None:
    with pytest.raises(StateError):
        records.list_select(db, _SELECT, order_by, 500)


@pytest.mark.parametrize("limit", [0, -1, 10001])
def test_list_select_refuses_bad_limits(db: Database, limit: int) -> None:
    with pytest.raises(ValidationError):
        records.list_select(db, _SELECT, "c.code", limit)


def test_list_select_refuses_bad_filter_columns(db: Database) -> None:
    with pytest.raises(StateError):
        records.list_select(db, _SELECT, "c.code", 500, ("c.code OR 1=1", "x"))


def test_list_coded_still_lists_by_code(db: Database) -> None:
    _seed(db)
    rows = records.list_coded(db, "customers", 500, ("status", None))
    assert [row["code"] for row in rows] == ["HTL-01", "HTL-02", "HTL-03"]
    with pytest.raises(StateError):
        records.list_coded(db, "audit_log", 500)


def _customer_values(code: str) -> dict[str, object]:
    return {"code": code, "name": "Delta", "kind": "hotel", "created_at": utc_now()}


def test_create_coded_inserts_and_audits(db: Database) -> None:
    row_id = records.create_coded(
        db, "ops", "customers", "customer", "customer", _customer_values("HTL-09")
    )
    row = db.query_one("SELECT code, status FROM customers WHERE id = ?", (row_id,))
    assert row == {"code": "HTL-09", "status": "active"}
    audit = db.query_one(
        "SELECT actor, action, entity, entity_id, detail FROM audit_log ORDER BY id DESC"
    )
    assert audit is not None
    assert audit["actor"] == "ops"
    assert audit["action"] == "customer.create"
    assert audit["entity_id"] == row_id
    assert '"HTL-09"' in str(audit["detail"])


def test_create_coded_refuses_duplicate_and_bad_shapes(db: Database) -> None:
    _seed(db)
    with pytest.raises(ConflictError):
        records.create_coded(
            db, "ops", "customers", "customer", "customer", _customer_values("HTL-01")
        )
    with pytest.raises(StateError):
        records.create_coded(db, "ops", "customers", "customer", "customer", {"name": "x"})
    with pytest.raises(StateError):
        records.insert_coded(db, "ops", "audit_log", "audit", {"code": "X-1"})
    with pytest.raises(StateError):
        records.insert_coded(db, "ops", "customers", "customer", {"code; DROP": "X-1"})
    with pytest.raises(StateError):
        records.insert_coded(db, "ops", "customers", "customer", {})


def test_insert_coded_explicit_detail_wins(db: Database) -> None:
    records.insert_coded(
        db,
        "ops",
        "customers",
        "customer",
        _customer_values("HTL-10"),
        {"code": "HTL-10", "source": "import"},
    )
    audit = db.query_one("SELECT detail FROM audit_log ORDER BY id DESC")
    assert audit is not None and '"import"' in str(audit["detail"])


def test_child_row_helpers_allowlist(db: Database) -> None:
    allowed = frozenset({"customers"})
    row_id = records.insert_child(db, "customers", _customer_values("HTL-11"), allowed)
    records.update_child(db, "customers", row_id, {"name": "Renamed"}, allowed)
    row = db.query_one("SELECT name FROM customers WHERE id = ?", (row_id,))
    assert row == {"name": "Renamed"}
    with pytest.raises(StateError):
        records.insert_child(db, "audit_log", {"code": "X"}, allowed)
    with pytest.raises(StateError):
        records.update_child(db, "customers", row_id, {"name; DROP": "x"}, allowed)
    with pytest.raises(StateError):
        records.upsert_child(db, "audit_log", {"id": 1}, {"code": "X"}, allowed)
