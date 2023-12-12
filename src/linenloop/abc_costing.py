"""Activity-based costing: cost pools, drivers, exact allocation.

Simple margin spreads overhead by revenue or not at all; ABC spreads
each pool by the activity that causes it -- wash cycles, deliveries,
kilograms, pieces. A pool states its period, driver and total; driver
quantities are recorded per customer or per contract; allocation is
largest-remainder apportionment (see :mod:`linenloop.tenders_common`)
so allocated cents reconcile to the pool total exactly, to the cent,
every time. Re-allocating an open pool replaces its allocations;
closing a pool freezes them, because a closed period's customer
profitability must not move when someone re-runs a report.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.records import list_coded_by_status
from linenloop.tenders_common import allocate_exact, check_period, fetch_coded, new_coded

DRIVER_KINDS = ("pieces", "deliveries", "kilograms", "wash_cycles", "contracts", "manual")
POOL_STATUSES = ("open", "allocated", "closed")
SUBJECT_KINDS = ("customer", "contract")
_SELECT = "SELECT * FROM abc_cost_pools WHERE code = ?"


@mutation
def create_cost_pool(
    db: Database,
    actor: str,
    code: str,
    name: str,
    driver_kind: str,
    period_start: str,
    period_end: str,
    total_cents: int,
) -> Row:
    code = new_coded(db, "abc_cost_pools", code, "cost pool", "pool code")
    start, end = check_period(period_start, period_end)
    cursor = db.execute(
        "INSERT INTO abc_cost_pools (code, name, driver_kind, period_start, period_end,"
        " total_cents, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(driver_kind, DRIVER_KINDS, "driver kind"),
            start,
            end,
            total_cents,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "abc.pool_create",
        "abc_cost_pool",
        int(cursor.lastrowid or 0),
        {"code": code, "total_cents": total_cents},
    )
    return get_cost_pool(db, code)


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


@mutation
def allocate_pool(db: Database, actor: str, pool_code: str) -> Row:
    """Allocate the pool exactly across its driver quantities."""
    pool = get_cost_pool(db, pool_code)
    _require_open(pool)
    subjects = _subject_rows(db, int(pool["id"]))
    if not subjects:
        raise StateError(f"cost pool {pool_code} has no driver quantities to allocate against")
    keyed = [
        (f"{row['subject_kind']}:{row['customer_code'] or row['contract_code']}", row)
        for row in subjects
    ]
    shares = allocate_exact(
        int(pool["total_cents"]), [(key, int(row["quantity"])) for key, row in keyed]
    )
    db.execute("DELETE FROM abc_allocations WHERE pool_id = ?", (pool["id"],))
    for key, row in keyed:
        db.execute(
            "INSERT INTO abc_allocations (pool_id, subject_kind, customer_id,"
            " contract_id, quantity, allocated_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                pool["id"],
                row["subject_kind"],
                row["customer_id"],
                row["contract_id"],
                row["quantity"],
                shares[key],
            ),
        )
    db.execute("UPDATE abc_cost_pools SET status = 'allocated' WHERE id = ?", (pool["id"],))
    allocated = sum(shares.values())
    db.audit(
        actor,
        "abc.allocate",
        "abc_cost_pool",
        int(pool["id"]),
        {"pool": pool_code, "total_cents": pool["total_cents"], "allocated_cents": allocated},
    )
    return {
        **get_cost_pool(db, pool_code),
        "allocated_cents": allocated,
        "difference_cents": int(pool["total_cents"]) - allocated,
        "allocations": list_allocations(db, pool_code),
    }


def list_allocations(db: Database, pool_code: str) -> list[Row]:
    pool = get_cost_pool(db, pool_code)
    return _subject_query(
        db,
        int(pool["id"]),
        "abc_allocations",
        "a",
        "a.quantity, a.allocated_cents",
        "a.allocated_cents DESC, cu.code, c.code",
    )


@mutation
def close_cost_pool(db: Database, actor: str, pool_code: str) -> Row:
    """Freeze an allocated pool; unallocated pools cannot close."""
    pool = get_cost_pool(db, pool_code)
    if pool["status"] == "closed":
        raise StateError(f"cost pool {pool_code} is already closed")
    if pool["status"] != "allocated":
        raise StateError(f"cost pool {pool_code} is {pool['status']}; allocate before closing")
    reconciliation = pool_reconciliation(db, pool_code)
    if reconciliation["difference_cents"] != 0:
        raise StateError(
            f"cost pool {pool_code} does not reconcile: difference"
            f" {reconciliation['difference_cents']} cents"
        )
    db.execute("UPDATE abc_cost_pools SET status = 'closed' WHERE id = ?", (pool["id"],))
    db.audit(actor, "abc.pool_close", "abc_cost_pool", int(pool["id"]), {"pool": pool_code})
    return get_cost_pool(db, pool_code)


def pool_reconciliation(db: Database, pool_code: str) -> Row:
    """Pool total against allocated total; difference must read zero."""
    pool = get_cost_pool(db, pool_code)
    row = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(allocated_cents), 0) AS allocated,"
        " COALESCE(SUM(quantity), 0) AS quantity FROM abc_allocations WHERE pool_id = ?",
        (pool["id"],),
    )
    drivers = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(quantity), 0) AS quantity"
        " FROM abc_driver_quantities WHERE pool_id = ?",
        (pool["id"],),
    )
    allocated = int(row["allocated"]) if row else 0
    return {
        "pool_code": pool_code,
        "status": pool["status"],
        "driver_kind": pool["driver_kind"],
        "total_cents": pool["total_cents"],
        "allocated_cents": allocated,
        "difference_cents": int(pool["total_cents"]) - allocated,
        "subjects": int(row["n"]) if row else 0,
        "driver_subjects": int(drivers["n"]) if drivers else 0,
        "driver_quantity": int(drivers["quantity"]) if drivers else 0,
        "reconciled": allocated == int(pool["total_cents"]),
    }


@mutation
def derive_driver_quantities(db: Database, actor: str, pool_code: str) -> Row:
    """Fill driver quantities from operations data for the pool period.

    Pieces and deliveries derive per contract from delivered lines;
    contracts counts active contracts per customer. Kilograms and wash
    cycles have no per-customer source in the schema, so they refuse
    rather than invent -- record those quantities manually.
    """
    pool = get_cost_pool(db, pool_code)
    _require_open(pool)
    kind = str(pool["driver_kind"])
    window = (pool["period_start"], pool["period_end"])
    if kind in ("pieces", "deliveries"):
        measure = "SUM(dl.quantity_actual)" if kind == "pieces" else "COUNT(DISTINCT d.id)"
        join = (
            " JOIN delivery_lines dl ON dl.delivery_id = d.id AND dl.kind = 'deliver'"
            if kind == "pieces"
            else ""
        )
        rows = db.query(
            f"SELECT c.code AS subject_code, {measure} AS quantity FROM deliveries d"  # noqa: S608
            f" JOIN contracts c ON c.id = d.contract_id{join}"
            " WHERE d.status = 'delivered' AND d.scheduled_on BETWEEN ? AND ?"
            " GROUP BY c.code",
            window,
        )
        subject_kind = "contract"
    elif kind == "contracts":
        rows = db.query(
            "SELECT cu.code AS subject_code, COUNT(*) AS quantity FROM contracts c"
            " JOIN customers cu ON cu.id = c.customer_id WHERE c.status = 'active'"
            " AND c.starts_on <= ? AND COALESCE(c.ends_on, '9999-12-31') >= ?"
            " GROUP BY cu.code",
            (window[1], window[0]),
        )
        subject_kind = "customer"
    else:
        raise ValidationError(
            f"driver {kind} has no operational source; record quantities manually"
        )
    recorded = 0
    for row in rows:
        if row["quantity"]:
            set_driver_quantity(
                db, actor, pool_code, subject_kind, str(row["subject_code"]), int(row["quantity"])
            )
            recorded += 1
    if not recorded:
        raise NotFoundError(f"no {kind} activity in the pool period to derive from")
    return {
        "pool_code": pool_code,
        "driver_kind": kind,
        "subjects_recorded": recorded,
        "quantities": list_driver_quantities(db, pool_code),
    }


@mutation
def copy_driver_quantities(db: Database, actor: str, from_pool_code: str, to_pool_code: str) -> Row:
    """Copy driver quantities between pools (next month starts like last).

    The target must be open and empty of drivers, so a copy can never
    silently merge two months' quantities into one allocation base.
    """
    source, target = get_cost_pool(db, from_pool_code), get_cost_pool(db, to_pool_code)
    _require_open(target)
    if list_driver_quantities(db, to_pool_code):
        raise StateError(f"cost pool {to_pool_code} already has driver quantities")
    subjects = _subject_rows(db, int(source["id"]))
    if not subjects:
        raise StateError(f"cost pool {from_pool_code} has no driver quantities to copy")
    for row in subjects:
        db.execute(
            "INSERT INTO abc_driver_quantities (pool_id, subject_kind, customer_id,"
            " contract_id, quantity) VALUES (?, ?, ?, ?, ?)",
            (
                target["id"],
                row["subject_kind"],
                row["customer_id"],
                row["contract_id"],
                row["quantity"],
            ),
        )
    db.audit(
        actor,
        "abc.drivers_copy",
        "abc_cost_pool",
        int(target["id"]),
        {"from": from_pool_code, "to": to_pool_code, "subjects": len(subjects)},
    )
    return {
        "from_pool": from_pool_code,
        "to_pool": to_pool_code,
        "subjects_copied": len(subjects),
        "quantities": list_driver_quantities(db, to_pool_code),
    }
