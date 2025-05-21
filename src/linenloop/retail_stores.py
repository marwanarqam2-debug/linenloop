"""Laundrette stores and their coin-op machines.

A store carries the consumer tax rate its orders are priced at; the
rate is snapshotted onto each order, so a later rate change never
reprices a placed order. A machine's cycle price must be a whole
number of its coin denomination -- a coin-op machine cannot take
fractional coins, so a price that needs one is refused at
registration, not discovered at the till. A store with an open till
or live consumer orders cannot close under them.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import check_transition, record_status_change
from linenloop.retail_common import (
    MACHINE_KINDS,
    MACHINE_STATUSES,
    STORE_STATUSES,
    create_row,
    get_row,
    list_rows,
    require_cents,
    require_count,
    stamp,
)

_STORE_SELECT = "SELECT x.* FROM retail_stores x"
_MACHINE_SELECT = (
    "SELECT x.*, s.code AS store_code FROM retail_machines x"
    " JOIN retail_stores s ON s.id = x.store_id"
)
_STORE_TRANSITIONS = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
_MACHINE_TRANSITIONS = {
    "active": ("out_of_service", "retired"),
    "out_of_service": ("active", "retired"),
    "retired": (),
}


@mutation
def add_store(
    db: Database,
    actor: str,
    code: str,
    name: str,
    tax_bps: int = 0,
    address: str = "",
) -> Row:
    """Register a laundrette store with its consumer tax rate."""
    code = v.require_code(code, "store code")
    create_row(
        db,
        actor,
        "retail_stores",
        "retail_store",
        "store",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "address": v.optional_text(address, "address"),
            "tax_bps": v.require_strict_int(tax_bps, "tax basis points", 0, 10_000),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "tax_bps": tax_bps},
    )
    return get_store(db, code)


def get_store(db: Database, code: str) -> Row:
    return get_row(db, _STORE_SELECT, code, "store")


def list_stores(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STORE_STATUSES)
    return list_rows(db, _STORE_SELECT, "x.code", limit, ("x.status", cleaned))


def require_active_store(db: Database, code: str) -> Row:
    row = get_store(db, code)
    if row["status"] != "active":
        raise StateError(f"store {code} is {row['status']}; retail trade needs an active store")
    return row


@mutation
def set_store_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Suspend, reactivate or close a store; closed is terminal."""
    status = v.require_choice(status, STORE_STATUSES, "status")
    row = get_store(db, code)
    check_transition(str(row["status"]), status, _STORE_TRANSITIONS, "store", code)
    if status == "closed":
        open_tills = db.query_one(
            "SELECT COUNT(*) AS n FROM retail_till_sessions WHERE store_id = ? AND status = 'open'",
            (row["id"],),
        )
        live_orders = db.query_one(
            "SELECT COUNT(*) AS n FROM retail_orders WHERE store_id = ?"
            " AND status IN ('placed','received','washing','ready')",
            (row["id"],),
        )
        if open_tills and int(open_tills["n"]):
            raise StateError(f"store {code} has an open till; close it before closing")
        if live_orders and int(live_orders["n"]):
            raise StateError(
                f"store {code} has {live_orders['n']} live consumer order(s);"
                " finish or cancel them first"
            )
    record_status_change(db, actor, "retail_stores", "retail_store", code, row, status)
    return get_store(db, code)


@mutation
def add_machine(
    db: Database,
    actor: str,
    code: str,
    store_code: str,
    kind: str,
    capacity_grams: int,
    cycle_price_cents: int,
    cycle_minutes: int,
    coin_value_cents: int = 25,
) -> Row:
    """Register a coin-op machine; price must be whole coins."""
    code = v.require_code(code, "machine code")
    store = require_active_store(db, store_code)
    price = require_cents(cycle_price_cents, "cycle price", 1)
    coin = require_cents(coin_value_cents, "coin value", 1)
    if price % coin:
        raise ValidationError(
            f"cycle price {price} cents is not a whole number of {coin}-cent coins"
        )
    create_row(
        db,
        actor,
        "retail_machines",
        "retail_machine",
        "machine",
        {
            "code": code,
            "store_id": store["id"],
            "kind": v.require_choice(kind, MACHINE_KINDS, "machine kind"),
            "capacity_grams": require_count(capacity_grams, "capacity grams", 1),
            "cycle_price_cents": price,
            "cycle_minutes": v.require_strict_int(cycle_minutes, "cycle minutes", 1, 600),
            "coin_value_cents": coin,
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "store": store_code, "cycle_price_cents": price},
    )
    return get_machine(db, code)


def get_machine(db: Database, code: str) -> Row:
    return get_row(db, _MACHINE_SELECT, code, "machine")


def list_machines(
    db: Database,
    store_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, MACHINE_STATUSES)
    store_id = get_store(db, store_code)["id"] if store_code else None
    return list_rows(
        db,
        _MACHINE_SELECT,
        "x.code",
        limit,
        ("x.store_id", store_id),
        ("x.status", cleaned),
    )


@mutation
def set_machine_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Take a machine out of service, return it, or retire it."""
    status = v.require_choice(status, MACHINE_STATUSES, "status")
    row = get_machine(db, code)
    check_transition(str(row["status"]), status, _MACHINE_TRANSITIONS, "machine", code)
    record_status_change(db, actor, "retail_machines", "retail_machine", code, row, status)
    return get_machine(db, code)
