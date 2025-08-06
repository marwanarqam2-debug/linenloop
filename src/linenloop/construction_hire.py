"""Tool and plant hire adjacency: items and hire contracts.

The same counter that exchanges workwear hires the mixer, the tower
and the generator. A hire item carries a daily rate, a deposit and
a replacement value; a contract reserves one item to one site for a
window and snapshots rate and deposit, so settlement prices the
deal that was made. An item is in exactly one place: available,
reserved, on hire, in maintenance or retired, and the contract
lifecycle in :mod:`linenloop.construction_offhire` moves it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.construction_common import (
    audit_row,
    create_row,
    fetch_coded,
    list_rows,
    plant_row,
    require_cents,
    stamp,
)
from linenloop.construction_sites import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError

HIRE_CATEGORIES = ("tool", "plant", "access", "lifting", "power")
ITEM_STATUSES = ("available", "reserved", "on_hire", "maintenance", "retired")
CONTRACT_STATUSES = ("reserved", "on_hire", "returned", "settled", "cancelled")

_ITEM_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM construction_hire_items x"
    " LEFT JOIN plants p ON p.id = x.plant_id"
)
_CONTRACT_SELECT = (
    "SELECT x.*, s.code AS site_code, h.code AS hire_item_code,"
    " h.name AS hire_item_name FROM construction_hire_contracts x"
    " JOIN construction_sites s ON s.id = x.site_id"
    " JOIN construction_hire_items h ON h.id = x.hire_item_id"
)


@mutation
def add_hire_item(
    db: Database,
    actor: str,
    code: str,
    name: str,
    category: str,
    daily_rate_cents: int,
    *,
    deposit_cents: int = 0,
    replacement_cents: int = 0,
    plant_code: str = "",
) -> Row:
    code = v.require_code(code, "hire item code")
    plant_id = int(plant_row(db, plant_code)["id"]) if plant_code else None
    create_row(
        db,
        actor,
        "construction_hire_items",
        "construction_hire_item",
        "hire item",
        {
            "code": code,
            "plant_id": plant_id,
            "name": v.require_text(name, "hire item name"),
            "category": v.require_choice(category, HIRE_CATEGORIES, "hire category"),
            "daily_rate_cents": require_cents(daily_rate_cents, "daily rate cents", 1),
            "deposit_cents": require_cents(deposit_cents, "deposit cents"),
            "replacement_cents": require_cents(replacement_cents, "replacement cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_hire_item(db, code)


def get_hire_item(db: Database, code: str) -> Row:
    return fetch_coded(db, _ITEM_SELECT, code, "hire item")


def list_hire_items(
    db: Database,
    status: str | None = None,
    category: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ITEM_STATUSES)
    cleaned_category = (
        v.require_choice(category, HIRE_CATEGORIES, "hire category") if category else None
    )
    return list_rows(
        db,
        _ITEM_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.category", cleaned_category),
    )


@mutation
def add_hire_contract(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    hire_item_code: str,
    starts_on: str,
    due_on: str,
) -> Row:
    code = v.require_code(code, "hire contract code")
    starts = v.parse_date(starts_on, "hire start date")
    due = v.parse_date(due_on, "hire due date")
    if due < starts:
        raise ValidationError("hire due date must not be before its start date")
    site = get_site(db, site_code)
    if str(site["status"]) != "active":
        raise ConflictError(f"construction site {site_code} is {site['status']}, not active")
    item = get_hire_item(db, hire_item_code)
    if str(item["status"]) != "available":
        raise ConflictError(f"hire item {hire_item_code} is {item['status']}, not available")
    create_row(
        db,
        actor,
        "construction_hire_contracts",
        "construction_hire_contract",
        "hire contract",
        {
            "code": code,
            "site_id": int(site["id"]),
            "hire_item_id": int(item["id"]),
            "starts_on": starts.isoformat(),
            "due_on": due.isoformat(),
            "daily_rate_cents": int(item["daily_rate_cents"]),
            "deposit_cents": int(item["deposit_cents"]),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE construction_hire_items SET status = 'reserved' WHERE id = ?",
        (item["id"],),
    )
    return get_hire_contract(db, code)


def get_hire_contract(db: Database, code: str) -> Row:
    return fetch_coded(db, _CONTRACT_SELECT, code, "hire contract")


def list_hire_contracts(
    db: Database,
    status: str | None = None,
    site_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CONTRACT_STATUSES)
    return list_rows(
        db,
        _CONTRACT_SELECT,
        "x.starts_on, x.code",
        limit,
        ("x.status", cleaned),
        ("s.code", site_code or None),
    )


@mutation
def cancel_hire_contract(db: Database, actor: str, code: str) -> Row:
    contract = get_hire_contract(db, code)
    if str(contract["status"]) != "reserved":
        raise StateError(
            f"hire contract {code} is {contract['status']}; only a reserved contract can cancel"
        )
    db.execute(
        "UPDATE construction_hire_contracts SET status = 'cancelled' WHERE id = ?",
        (contract["id"],),
    )
    db.execute(
        "UPDATE construction_hire_items SET status = 'available' WHERE id = ?",
        (contract["hire_item_id"],),
    )
    audit_row(
        db,
        actor,
        "construction_hire_contract.cancel",
        "construction_hire_contract",
        int(contract["id"]),
        {"code": code},
    )
    return get_hire_contract(db, code)
