"""Banqueting linen packages: the per-guest recipe for an event.

A package prices what a guest consumes -- table linen, napkins,
chair covers -- as milli-quantities per guest with a spare share
for the inevitable extra settings, plus the fixed economics of the
room: base price per guest, setup and teardown fees, and the
per-piece damage fee. Packages may be house-wide or negotiated for
one customer; an order snapshots every price at creation, so
repricing a package never rewrites a confirmed event.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.hospitality_common import (
    audit_create,
    ceil_div,
    move_status,
    require_active_customer,
    require_active_item,
    require_bps,
    require_cents,
    require_count,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select

EVENT_KINDS = ("wedding", "conference", "banquet", "gala", "meeting", "exhibition", "other")
PACKAGE_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}

_SELECT = (
    "SELECT pk.*, c.code AS customer_code FROM event_packages pk"
    " LEFT JOIN customers c ON c.id = pk.customer_id"
)


@mutation
def create_package(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    base_price_cents: int,
    min_guests: int,
    max_guests: int | None,
    setup_fee_cents: int,
    teardown_fee_cents: int,
    damage_fee_cents: int,
    customer_code: str | None = None,
    valid_from: str | None = None,
    valid_to: str | None = None,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "event_packages", code, "event package")
    customer_id = None
    if customer_code is not None:
        customer_id = int(require_active_customer(db, customer_code)["id"])
    require_count(min_guests, "minimum guests", 1, 100000)
    if max_guests is not None:
        require_count(max_guests, "maximum guests", 1, 100000)
        if max_guests < min_guests:
            raise ValidationError("maximum guests must not be below minimum guests")
    start = v.parse_date(valid_from, "valid from") if valid_from else None
    end = v.parse_date(valid_to, "valid to") if valid_to else None
    if start is not None and end is not None and end < start:
        raise ValidationError("valid to must not be before valid from")
    cursor = db.execute(
        "INSERT INTO event_packages (code, customer_id, name, kind, base_price_cents,"
        " min_guests, max_guests, setup_fee_cents, teardown_fee_cents, damage_fee_cents,"
        " valid_from, valid_to, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_id,
            v.require_text(name, "name"),
            v.require_choice(kind, EVENT_KINDS, "kind"),
            require_cents(base_price_cents, "base price per guest"),
            min_guests,
            max_guests,
            require_cents(setup_fee_cents, "setup fee"),
            require_cents(teardown_fee_cents, "teardown fee"),
            require_cents(damage_fee_cents, "damage fee per piece"),
            start.isoformat() if start else None,
            end.isoformat() if end else None,
            actor,
            utc_now(),
        ),
    )
    audit_create(db, actor, "event_package", int(cursor.lastrowid or 0), {"code": code})
    return get_package(db, code)


def get_package(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE pk.code = ?", code, "event package")
    row["lines"] = db.query(
        "SELECT l.*, i.code AS item_code, i.name AS item_name"
        " FROM event_package_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.package_id = ? ORDER BY i.code",
        (row["id"],),
    )
    return row


def list_packages(
    db: Database, customer_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, PACKAGE_STATUSES)
    return list_select(
        db, _SELECT, "pk.code", limit, ("c.code", customer_code), ("pk.status", status)
    )


@mutation
def set_package_line(
    db: Database,
    actor: str,
    package_code: str,
    item_code: str,
    qty_per_guest_milli: int,
    unit_price_cents: int,
    spare_bps: int,
) -> Row:
    package = get_package(db, package_code)
    if package["status"] != "active":
        raise StateError(f"package {package_code} is {package['status']}")
    item = require_active_item(db, item_code)
    require_count(qty_per_guest_milli, "quantity per guest milli", 1, 1000000)
    require_cents(unit_price_cents, "unit price")
    require_bps(spare_bps, "spare bps", maximum=10000)
    db.execute(
        "INSERT INTO event_package_lines (package_id, item_id, qty_per_guest_milli,"
        " unit_price_cents, spare_bps) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(package_id, item_id) DO UPDATE SET"
        " qty_per_guest_milli = excluded.qty_per_guest_milli,"
        " unit_price_cents = excluded.unit_price_cents, spare_bps = excluded.spare_bps",
        (package["id"], item["id"], qty_per_guest_milli, unit_price_cents, spare_bps),
    )
    db.audit(
        actor,
        "event_package.line",
        "event_package",
        int(package["id"]),
        {"code": package_code, "item": item_code},
    )
    return get_package(db, package_code)


@mutation
def retire_package(db: Database, actor: str, code: str) -> Row:
    package = get_package(db, code)
    open_orders = db.query_one(
        "SELECT COUNT(*) AS n FROM event_orders WHERE package_id = ?"
        " AND status IN ('draft', 'confirmed', 'setup', 'in_service', 'teardown')",
        (package["id"],),
    )
    if open_orders and int(open_orders["n"]) > 0:
        raise StateError(f"package {code} still has {open_orders['n']} open event order(s)")
    move_status(
        db, actor, "event_packages", "event_package", package, code, "retired", _TRANSITIONS
    )
    return get_package(db, code)


def package_quantity(guests: int, qty_per_guest_milli: int, spare_bps: int) -> int:
    """Pieces for a guest count: per-guest recipe plus spare, rounded up."""
    return ceil_div(guests * qty_per_guest_milli * (10000 + spare_bps), 1000 * 10000)


def check_package_for_event(package: Row, customer_id: int, guests: int, event_date: str) -> None:
    """Eligibility of a package for one event, with named refusals."""
    if package["status"] != "active":
        raise StateError(f"package {package['code']} is {package['status']}")
    if package["customer_id"] is not None and int(package["customer_id"]) != customer_id:
        raise StateError(
            f"package {package['code']} is negotiated for customer {package['customer_code']}"
        )
    if guests < int(package["min_guests"]):
        raise ValidationError(
            f"package {package['code']} needs at least {package['min_guests']} guests"
        )
    if package["max_guests"] is not None and guests > int(package["max_guests"]):
        raise ValidationError(
            f"package {package['code']} allows at most {package['max_guests']} guests"
        )
    if package["valid_from"] and event_date < str(package["valid_from"]):
        raise ValidationError(
            f"package {package['code']} is not valid before {package['valid_from']}"
        )
    if package["valid_to"] and event_date > str(package["valid_to"]):
        raise ValidationError(f"package {package['code']} expired on {package['valid_to']}")
    if not package["lines"]:
        raise StateError(f"package {package['code']} has no lines; nothing to set")
