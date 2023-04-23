"""Contracts: what each customer rents, at what par level, on which days.

A par level is the quantity of an item that must be on site at the customer
at all times. Deliveries top the site up to par; collections bring soiled
stock back. Contract lines may override the catalogue rental price.
"""

from __future__ import annotations

from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.plants import default_plant, require_active_plant
from linenloop.records import optional_where
from linenloop.sites import require_active_site
from linenloop.tenancy_isolation import require_same_tenant
from linenloop.validation import (
    format_weekdays,
    parse_date,
    parse_weekdays,
    require_choice,
    require_code,
    require_int,
)

CONTRACT_STATUSES = ("draft", "active", "paused", "ended")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "ended"),
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}


@mutation
def add_contract(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    starts_on: str,
    ends_on: str | None = None,
    delivery_weekdays: str = "mon,wed,fri",
    minimum_charge_cents: int = 0,
    site_code: str | None = None,
    plant_code: str | None = None,
) -> Row:
    code = require_code(code)
    start = parse_date(starts_on, "start date")
    end = parse_date(ends_on, "end date") if ends_on else None
    if end is not None and end < start:
        raise ValidationError("end date must not be before start date")
    weekdays = format_weekdays(parse_weekdays(delivery_weekdays, "delivery weekdays"))
    customer = get_customer(db, customer_code)
    if customer["status"] == "closed":
        raise StateError(f"customer {customer_code} is closed")
    site_id = None
    if site_code:
        site_id = int(require_active_site(db, customer_code, site_code)["id"])
    # A contract is served by one plant: named, else the default plant
    # when one exists, else the unassigned legacy pool.
    serving_plant: str | None = plant_code
    if plant_code:
        plant_id: int | None = int(require_active_plant(db, plant_code)["id"])
    else:
        fallback = default_plant(db)
        plant_id = int(fallback["id"]) if fallback else None
        serving_plant = str(fallback["code"]) if fallback else None
    # Tenancy guard: a contract must not join entities assigned to
    # different tenants. Unassigned entities stay linkable so tenancy
    # can be adopted gradually (see tenancy_isolation).
    if site_code:
        require_same_tenant(db, "customer", customer_code, "site", f"{customer_code}/{site_code}")
    if serving_plant:
        require_same_tenant(db, "customer", customer_code, "plant", serving_plant)
    if db.query_one("SELECT id FROM contracts WHERE code = ?", (code,)):
        raise ConflictError(f"contract code already exists: {code}")
    cursor = db.execute(
        "INSERT INTO contracts (code, customer_id, site_id, plant_id, starts_on,"
        " ends_on, delivery_weekdays, minimum_charge_cents, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site_id,
            plant_id,
            start.isoformat(),
            end.isoformat() if end else None,
            weekdays,
            require_int(minimum_charge_cents, "minimum charge", minimum=0),
            utc_now(),
        ),
    )
    contract_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "contract.add",
        "contract",
        contract_id,
        {"code": code, "customer": customer_code},
    )
    return get_contract(db, code)


def get_contract(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT c.*, cu.code AS customer_code, cu.name AS customer_name,"
        " s.code AS site_code, s.name AS site_name, p.code AS plant_code"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " LEFT JOIN plants p ON p.id = c.plant_id"
        " WHERE c.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"no such contract: {code}")
    return row


def list_contracts(
    db: Database, customer_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    where, params = optional_where(("cu.code", customer_code), ("c.status", status))
    return db.query(
        "SELECT c.*, cu.code AS customer_code, s.code AS site_code,"  # noqa: S608
        " p.code AS plant_code FROM contracts c"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " LEFT JOIN plants p ON p.id = c.plant_id"
        f"{where} ORDER BY c.code LIMIT ?",
        (*params, limit),
    )


@mutation
def set_contract_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = require_choice(status, CONTRACT_STATUSES, "status")
    contract = get_contract(db, code)
    current = str(contract["status"])
    if status not in _TRANSITIONS[current]:
        raise StateError(f"contract {code} cannot move from {current} to {status}")
    if status == "active":
        customer = get_customer(db, str(contract["customer_code"]))
        if customer["status"] != "active":
            raise StateError(
                f"customer {contract['customer_code']} is {customer['status']};"
                " contracts can only activate for active customers"
            )
        lines = db.query_one(
            "SELECT COUNT(*) AS n FROM contract_lines WHERE contract_id = ?",
            (contract["id"],),
        )
        if not lines or int(lines["n"]) == 0:
            raise StateError(f"contract {code} has no lines; add par levels first")
    db.execute("UPDATE contracts SET status = ? WHERE id = ?", (status, contract["id"]))
    db.audit(
        actor,
        "contract.status",
        "contract",
        int(contract["id"]),
        {"from": current, "to": status},
    )
    return get_contract(db, code)


@mutation
def set_contract_line(
    db: Database,
    actor: str,
    contract_code: str,
    item_code: str,
    par_level: int,
    rental_cents: int | None = None,
) -> Row:
    """Create or replace a par-level line. A par of zero removes the line."""
    require_int(par_level, "par level", 0, 1000000)
    if rental_cents is not None:
        require_int(rental_cents, "rental price", minimum=0)
    contract = get_contract(db, contract_code)
    if contract["status"] == "ended":
        raise StateError(f"contract {contract_code} has ended")
    item = get_item(db, item_code)
    if item["status"] == "retired" and par_level > 0:
        raise StateError(f"item {item_code} is retired")
    if par_level == 0:
        db.execute(
            "DELETE FROM contract_lines WHERE contract_id = ? AND item_id = ?",
            (contract["id"], item["id"]),
        )
    else:
        db.execute(
            "INSERT INTO contract_lines (contract_id, item_id, par_level, rental_cents)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(contract_id, item_id) DO UPDATE SET"
            " par_level = excluded.par_level, rental_cents = excluded.rental_cents",
            (contract["id"], item["id"], par_level, rental_cents),
        )
    db.audit(
        actor,
        "contract.line",
        "contract",
        int(contract["id"]),
        {"item": item_code, "par_level": par_level},
    )
    return get_contract(db, contract_code)


def list_contract_lines(db: Database, contract_code: str) -> list[Row]:
    contract = get_contract(db, contract_code)
    return db.query(
        "SELECT i.code AS item_code, i.name AS item_name, cl.par_level,"
        " COALESCE(cl.rental_cents, i.rental_cents) AS rental_cents,"
        " cl.rental_cents AS rental_override_cents"
        " FROM contract_lines cl JOIN items i ON i.id = cl.item_id"
        " WHERE cl.contract_id = ? ORDER BY i.code",
        (contract["id"],),
    )
