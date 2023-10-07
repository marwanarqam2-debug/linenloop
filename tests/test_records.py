"""Shared record plumbing: list_select and its identifier guards."""

from __future__ import annotations

import pytest
from tests.conftest import make_customer

from linenloop import records
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError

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
