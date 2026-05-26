"""ABC cost pools and driver quantities: the storage primitives.

Split out of :mod:`linenloop.abc_costing` (round CA). This module owns
what a pool is and which driver quantities it holds; abc_costing owns
what happens to them (exact allocation, closing, deriving and copying
quantities). The dependency runs one way -- abc_costing imports these
primitives and re-exports the public names, so existing callers keep
importing everything from abc_costing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import list_coded_by_status
from linenloop.tenders_common import fetch_coded

__all__ = [
    "DRIVER_KINDS",
    "POOL_STATUSES",
    "SUBJECT_KINDS",
    "get_cost_pool",
    "list_cost_pools",
    "list_driver_quantities",
    "set_driver_quantity",
]

DRIVER_KINDS = ("pieces", "deliveries", "kilograms", "wash_cycles", "contracts", "manual")
POOL_STATUSES = ("open", "allocated", "closed")
SUBJECT_KINDS = ("customer", "contract")
_SELECT = "SELECT * FROM abc_cost_pools WHERE code = ?"


def get_cost_pool(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "cost pool", "pool code")


def list_cost_pools(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    return list_coded_by_status(db, "abc_cost_pools", POOL_STATUSES, status, limit)


def _subject_ids(db: Database, kind: str, code: str) -> tuple[int | None, int | None]:
    kind = v.require_choice(kind, SUBJECT_KINDS, "subject kind")
    if kind == "customer":
        return int(get_customer(db, code)["id"]), None
    return None, int(get_contract(db, code)["id"])


def _require_open(pool: Row) -> None:
    if pool["status"] == "closed":
        raise StateError(f"cost pool {pool['code']} is closed; its allocation is frozen")


@mutation
def set_driver_quantity(
    db: Database, actor: str, pool_code: str, subject_kind: str, subject_code: str, quantity: int
) -> Row:
    """Record one subject's driver quantity (zero removes the subject)."""
    pool = get_cost_pool(db, pool_code)
    _require_open(pool)
    v.require_int(quantity, "driver quantity", 0, 10**12)
    customer_id, contract_id = _subject_ids(db, subject_kind, subject_code)
    # NULLs defeat the UNIQUE constraint, so replace by explicit delete.
    db.execute(
        "DELETE FROM abc_driver_quantities WHERE pool_id = ? AND subject_kind = ?"
        " AND customer_id IS ? AND contract_id IS ?",
        (pool["id"], subject_kind, customer_id, contract_id),
    )
    if quantity:
        db.execute(
            "INSERT INTO abc_driver_quantities (pool_id, subject_kind, customer_id,"
            " contract_id, quantity) VALUES (?, ?, ?, ?, ?)",
            (pool["id"], subject_kind, customer_id, contract_id, quantity),
        )
    if pool["status"] == "allocated":
        db.execute("UPDATE abc_cost_pools SET status = 'open' WHERE id = ?", (pool["id"],))
        db.execute("DELETE FROM abc_allocations WHERE pool_id = ?", (pool["id"],))
    db.audit(
        actor,
        "abc.driver_set",
        "abc_cost_pool",
        int(pool["id"]),
        {"pool": pool_code, "subject": f"{subject_kind}:{subject_code}", "quantity": quantity},
    )
    return {
        "pool_code": pool_code,
        "subject_kind": subject_kind,
        "subject_code": subject_code,
        "quantity": quantity,
    }


def _subject_query(
    db: Database, pool_id: int, table: str, alias: str, extra: str, order: str
) -> list[Row]:
    """Driver/allocation rows with subject codes resolved, one join shape.

    Table, alias and column fragments are literals chosen in this
    module, never caller input; the pool id is bound.
    """
    return db.query(
        f"SELECT {alias}.subject_kind, cu.code AS customer_code, c.code AS contract_code,"  # noqa: S608
        f" {extra} FROM {table} {alias}"
        f" LEFT JOIN customers cu ON cu.id = {alias}.customer_id"
        f" LEFT JOIN contracts c ON c.id = {alias}.contract_id"
        f" WHERE {alias}.pool_id = ? ORDER BY {order}",
        (pool_id,),
    )


def list_driver_quantities(db: Database, pool_code: str) -> list[Row]:
    pool = get_cost_pool(db, pool_code)
    return _subject_query(
        db,
        int(pool["id"]),
        "abc_driver_quantities",
        "d",
        "d.quantity",
        "d.subject_kind, cu.code, c.code",
    )


def _subject_rows(db: Database, pool_id: int) -> list[Row]:
    return db.query(
        "SELECT d.subject_kind, d.customer_id, d.contract_id, d.quantity,"
        " cu.code AS customer_code, c.code AS contract_code"
        " FROM abc_driver_quantities d LEFT JOIN customers cu ON cu.id = d.customer_id"
        " LEFT JOIN contracts c ON c.id = d.contract_id WHERE d.pool_id = ?",
        (pool_id,),
    )
