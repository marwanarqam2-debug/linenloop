"""Banqueting event orders and their state machine.

An order is one room, one sitting: draft while it is priced,
confirmed once the venue window is held against every other event
at the site, then setup, in service, teardown, completed -- or
cancelled, with a fee that steps up as the date approaches. Prices
snapshot from the package (or the manual line) at creation; the
estimate the cancellation fee reads is the same arithmetic the
bill later settles, so the two can never disagree about value.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.event_packages import (
    EVENT_KINDS,
    check_package_for_event,
    get_package,
    package_quantity,
)
from linenloop.hospitality_common import (
    audit_create,
    require_active_item,
    require_cents,
    require_count,
    require_customer_site_plant,
    require_moment,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select

EVENT_STATUSES = ("draft", "confirmed", "setup", "in_service", "teardown", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "cancelled"),
    "confirmed": ("setup", "cancelled"),
    "setup": ("in_service",),
    "in_service": ("teardown",),
    "teardown": ("completed",),
    "completed": (),
    "cancelled": (),
}
OPEN_STATUSES = ("confirmed", "setup", "in_service", "teardown")

_SELECT = (
    "SELECT o.*, c.code AS customer_code, s.code AS site_code,"
    " p.code AS plant_code, ct.code AS contract_code, pk.code AS package_code"
    " FROM event_orders o JOIN customers c ON c.id = o.customer_id"
    " JOIN customer_sites s ON s.id = o.site_id"
    " JOIN plants p ON p.id = o.plant_id"
    " LEFT JOIN contracts ct ON ct.id = o.contract_id"
    " LEFT JOIN event_packages pk ON pk.id = o.package_id"
)


@mutation
def create_event(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    plant_code: str,
    name: str,
    kind: str,
    venue: str,
    starts_at: str,
    ends_at: str,
    setup_at: str,
    teardown_at: str,
    guests: int,
    package_code: str | None = None,
    contract_code: str | None = None,
    setup_fee_cents: int = 0,
    teardown_fee_cents: int = 0,
    damage_fee_cents: int = 0,
    base_price_cents: int = 0,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "event_orders", code, "event order")
    customer, site, plant = require_customer_site_plant(db, customer_code, site_code, plant_code)
    starts = require_moment(starts_at, "starts at")
    ends = require_moment(ends_at, "ends at")
    setup = require_moment(setup_at, "setup at")
    teardown = require_moment(teardown_at, "teardown at")
    if not setup < starts < ends < teardown:
        raise ValidationError("event window must run setup < start < end < teardown")
    require_count(guests, "guests", 1, 100000)
    contract_id = None
    if contract_code is not None:
        contract = get_contract(db, contract_code)
        if int(contract["customer_id"]) != int(customer["id"]):
            raise StateError(f"contract {contract_code} belongs to {contract['customer_code']}")
        if contract["site_id"] is not None and int(contract["site_id"]) != int(site["id"]):
            raise StateError(f"contract {contract_code} is for site {contract['site_code']}")
        if contract["status"] != "active":
            raise StateError(f"contract {contract_code} is {contract['status']}")
        contract_id = int(contract["id"])
    package = None
    if package_code is not None:
        package = get_package(db, package_code)
        check_package_for_event(package, int(customer["id"]), guests, starts[:10])
        base_price_cents = int(package["base_price_cents"])
        setup_fee_cents = int(package["setup_fee_cents"])
        teardown_fee_cents = int(package["teardown_fee_cents"])
        damage_fee_cents = int(package["damage_fee_cents"])
    cursor = db.execute(
        "INSERT INTO event_orders (code, customer_id, site_id, plant_id, contract_id,"
        " package_id, name, kind, venue, event_date, starts_at, ends_at, setup_at,"
        " teardown_at, guests, base_price_cents, setup_fee_cents, teardown_fee_cents,"
        " damage_fee_cents, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site["id"],
            plant["id"],
            contract_id,
            int(package["id"]) if package else None,
            v.require_text(name, "name"),
            v.require_choice(kind, EVENT_KINDS, "kind"),
            v.require_text(venue, "venue"),
            starts[:10],
            starts,
            ends,
            setup,
            teardown,
            guests,
            require_cents(base_price_cents, "base price per guest"),
            require_cents(setup_fee_cents, "setup fee"),
            require_cents(teardown_fee_cents, "teardown fee"),
            require_cents(damage_fee_cents, "damage fee per piece"),
            actor,
            utc_now(),
        ),
    )
    order_id = int(cursor.lastrowid or 0)
    if package is not None:
        _apply_package_lines(db, order_id, package, guests)
    audit_create(
        db, actor, "event_order", order_id, {"code": code, "venue": venue, "guests": guests}
    )
    return get_event(db, code)


def _apply_package_lines(db: Database, order_id: int, package: Row, guests: int) -> None:
    for line in package["lines"]:
        item = require_active_item(db, str(line["item_code"]))
        db.execute(
            "INSERT INTO event_order_lines (order_id, item_id, source, quantity,"
            " unit_price_cents, replacement_cents) VALUES (?, ?, 'package', ?, ?, ?)"
            " ON CONFLICT(order_id, item_id) DO UPDATE SET quantity = excluded.quantity,"
            " unit_price_cents = excluded.unit_price_cents",
            (
                order_id,
                item["id"],
                package_quantity(guests, int(line["qty_per_guest_milli"]), int(line["spare_bps"])),
                line["unit_price_cents"],
                item["replacement_cents"],
            ),
        )


def get_event(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE o.code = ?", code, "event order")
    row["lines"] = event_lines(db, int(row["id"]))
    row["estimate_cents"] = estimate_cents(row)
    return row


def event_lines(db: Database, order_id: int) -> list[Row]:
    return db.query(
        "SELECT l.*, i.code AS item_code, i.name AS item_name, i.weight_grams"
        " FROM event_order_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.order_id = ? ORDER BY i.code",
        (order_id,),
    )


def estimate_cents(order: Row) -> int:
    """Base per guest, fees, and ordered linen at snapshot prices."""
    linen = sum(int(line["quantity"]) * int(line["unit_price_cents"]) for line in order["lines"])
    return (
        int(order["guests"]) * int(order["base_price_cents"])
        + int(order["setup_fee_cents"])
        + int(order["teardown_fee_cents"])
        + linen
    )


def list_events(
    db: Database,
    customer_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    event_date: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, EVENT_STATUSES)
    if event_date is not None:
        event_date = v.parse_date(event_date, "event date").isoformat()
    return list_select(
        db,
        _SELECT,
        "o.event_date, o.starts_at, o.code",
        limit,
        ("c.code", customer_code),
        ("s.code", site_code),
        ("o.status", status),
        ("o.event_date", event_date),
    )


@mutation
def set_event_line(
    db: Database, actor: str, event_code: str, item_code: str, quantity: int, unit_price_cents: int
) -> Row:
    order = get_event(db, event_code)
    if order["status"] != "draft":
        raise StateError(f"event {event_code} is {order['status']}; lines change only in draft")
    item = require_active_item(db, item_code)
    require_count(quantity, "quantity", 1, 1000000)
    require_cents(unit_price_cents, "unit price")
    db.execute(
        "INSERT INTO event_order_lines (order_id, item_id, source, quantity,"
        " unit_price_cents, replacement_cents) VALUES (?, ?, 'manual', ?, ?, ?)"
        " ON CONFLICT(order_id, item_id) DO UPDATE SET source = 'manual',"
        " quantity = excluded.quantity, unit_price_cents = excluded.unit_price_cents",
        (order["id"], item["id"], quantity, unit_price_cents, item["replacement_cents"]),
    )
    db.audit(
        actor,
        "event_order.line",
        "event_order",
        int(order["id"]),
        {"code": event_code, "item": item_code, "quantity": quantity},
    )
    return get_event(db, event_code)


@mutation
def update_guests(db: Database, actor: str, event_code: str, guests: int) -> Row:
    """Re-price a draft for a new guest count, re-deriving package lines."""
    order = get_event(db, event_code)
    if order["status"] != "draft":
        raise StateError(f"event {event_code} is {order['status']}; guests change only in draft")
    require_count(guests, "guests", 1, 100000)
    if order["package_id"] is not None:
        package = get_package(db, str(order["package_code"]))
        check_package_for_event(
            package, int(order["customer_id"]), guests, str(order["event_date"])
        )
        _apply_package_lines(db, int(order["id"]), package, guests)
    db.execute("UPDATE event_orders SET guests = ? WHERE id = ?", (guests, order["id"]))
    db.audit(
        actor,
        "event_order.guests",
        "event_order",
        int(order["id"]),
        {"code": event_code, "from": order["guests"], "to": guests},
    )
    return get_event(db, event_code)


def venue_conflicts(db: Database, order: Row) -> list[Row]:
    """Open events holding the same venue over an overlapping window."""
    return db.query(
        "SELECT code, venue, setup_at, teardown_at, status FROM event_orders"
        " WHERE site_id = ? AND venue = ? AND id != ?"
        " AND status IN ('confirmed', 'setup', 'in_service', 'teardown')"
        " AND setup_at < ? AND teardown_at > ? ORDER BY setup_at, code",
        (order["site_id"], order["venue"], order["id"], order["teardown_at"], order["setup_at"]),
    )
