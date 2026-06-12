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
from linenloop.abc_pools import (
    DRIVER_KINDS,
    POOL_STATUSES,
    SUBJECT_KINDS,
    _require_open,
    _subject_query,
    _subject_rows,
    get_cost_pool,
    list_cost_pools,
    list_driver_quantities,
    set_driver_quantity,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.records import insert_coded
from linenloop.tenders_common import allocate_exact, check_period, new_coded

# Pool/driver names are re-exported from abc_pools (see its docstring).
__all__ = [
    "DRIVER_KINDS",
    "POOL_STATUSES",
    "SUBJECT_KINDS",
    "allocate_pool",
    "close_cost_pool",
    "copy_driver_quantities",
    "create_cost_pool",
    "derive_driver_quantities",
    "get_cost_pool",
    "list_allocations",
    "list_cost_pools",
    "list_driver_quantities",
    "pool_reconciliation",
    "set_driver_quantity",
]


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
    insert_coded(
        db,
        actor,
        "abc_cost_pools",
        "abc_cost_pool",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "driver_kind": v.require_choice(driver_kind, DRIVER_KINDS, "driver kind"),
            "period_start": start,
            "period_end": end,
            "total_cents": total_cents,
            "created_at": utc_now(),
        },
        {"code": code, "total_cents": total_cents},
        action="abc.pool_create",
    )
    return get_cost_pool(db, code)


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
