"""Stay properties and units: kind must fit property, capacity must fit
kind, and retiring refuses while live units or occupants remain.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp
from linenloop.stay_common import (
    PROPERTY_KINDS,
    UNIT_KINDS,
    UNIT_KINDS_BY_PROPERTY,
    count_rows,
    require_count,
)

PROPERTY_STATUSES = ("active", "paused", "retired")
UNIT_STATUSES = ("active", "maintenance", "retired")
_PROPERTY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
_UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
_PROPERTY_SELECT = (
    "SELECT x.*, cu.code AS customer_code FROM stay_properties x"
    " JOIN customers cu ON cu.id = x.customer_id"
)
_UNIT_SELECT = (
    "SELECT x.*, p.code AS property_code, p.kind AS property_kind,"
    " p.status AS property_status FROM stay_units x"
    " JOIN stay_properties p ON p.id = x.property_id"
)


@mutation
def add_property(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    customer_code: str,
    checkin_time: str = "15:00",
    checkout_time: str = "10:00",
) -> Row:
    """Register a stay property for an existing customer."""
    customer = get_customer(db, customer_code)
    if customer["status"] != "active":
        raise StateError(
            f"customer {customer_code} is {customer['status']};"
            " only an active customer opens a stay property"
        )
    checkin = v.require_time(checkin_time, "check-in time")
    checkout = v.require_time(checkout_time, "check-out time")
    if checkout >= checkin:
        raise ValidationError(
            "check-out time must be before check-in time, or a turnover"
            " window between occupants cannot exist"
        )
    code = v.require_code(code, "property code")
    create_coded(
        db,
        actor,
        "stay_properties",
        "stay_property",
        "stay property",
        {
            "code": code,
            "name": v.require_text(name, "property name"),
            "kind": v.require_choice(kind, PROPERTY_KINDS, "property kind"),
            "customer_id": int(customer["id"]),
            "checkin_time": checkin,
            "checkout_time": checkout,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_property(db, code)


def get_property(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PROPERTY_SELECT, code, "stay property")


def list_properties(
    db: Database,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROPERTY_STATUSES)
    kind_cleaned = v.require_choice(kind, PROPERTY_KINDS, "property kind") if kind else None
    return list_select(
        db, _PROPERTY_SELECT, "x.code", limit, ("x.status", cleaned), ("x.kind", kind_cleaned)
    )


def property_detail(db: Database, code: str) -> Row:
    """One property with its unit, capacity and occupancy facts."""
    prop = get_property(db, code)
    units = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(sleeps), 0) AS sleeps"
        " FROM stay_units WHERE property_id = ? GROUP BY status",
        (prop["id"],),
    )
    by_status = {str(row["status"]): row for row in units}
    active = by_status.get("active", {"n": 0, "sleeps": 0})
    return {
        **prop,
        "unit_count": sum(int(row["n"]) for row in units),
        "active_units": int(active["n"]),
        "maintenance_units": int(by_status.get("maintenance", {"n": 0})["n"]),
        "total_sleeps": int(active["sleeps"]),
        "live_bookings": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_bookings b"
            " JOIN stay_units u ON u.id = b.unit_id"
            " WHERE u.property_id = ? AND b.status IN ('reserved', 'checked_in')",
            (prop["id"],),
        ),
        "active_terms": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_term_contracts t"
            " JOIN stay_units u ON u.id = t.unit_id"
            " WHERE u.property_id = ? AND t.status = 'active'",
            (prop["id"],),
        ),
        "open_seasons": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_seasons WHERE property_id = ? AND status = 'open'",
            (prop["id"],),
        ),
    }


@mutation
def set_property_status(db: Database, actor: str, code: str, status: str) -> Row:
    prop = get_property(db, code)
    if status.strip().lower() == "retired":
        live_units = count_rows(
            db,
            "SELECT COUNT(*) AS n FROM stay_units"
            " WHERE property_id = ? AND status IN ('active', 'maintenance')",
            (prop["id"],),
        )
        if live_units:
            raise StateError(
                f"stay property {code} still has {live_units} live unit(s); retire them first"
            )
    move_status(
        db,
        actor,
        "stay_properties",
        "stay_property",
        "stay property",
        prop,
        status,
        _PROPERTY_TRANSITIONS,
    )
    return get_property(db, code)


def require_active_property(db: Database, code: str) -> Row:
    """The property new occupancy work may be booked against."""
    prop = get_property(db, code)
    if prop["status"] != "active":
        raise StateError(
            f"stay property {code} is {prop['status']}; only an active property takes work"
        )
    return prop


@mutation
def add_unit(
    db: Database,
    actor: str,
    code: str,
    property_code: str,
    name: str,
    unit_kind: str,
    sleeps: int,
    bedrooms: int = 0,
    bathrooms: int = 1,
    floor_label: str = "",
    accessible: bool = False,
) -> Row:
    """Add a unit whose kind and capacity fit its property."""
    prop = get_property(db, property_code)
    if prop["status"] == "retired":
        raise StateError(f"stay property {property_code} is retired; it takes no new units")
    kind = v.require_choice(unit_kind, UNIT_KINDS, "unit kind")
    allowed = UNIT_KINDS_BY_PROPERTY[str(prop["kind"])]
    if kind not in allowed:
        raise ValidationError(
            f"a {prop['kind']} property holds {', '.join(allowed)} units, not {kind}"
        )
    sleeps = require_count(sleeps, "sleeps", 1, 20)
    bedrooms = require_count(bedrooms, "bedrooms", 0, 10)
    bathrooms = require_count(bathrooms, "bathrooms", 0, 5)
    if kind == "ensuite_room" and sleeps != 1:
        raise ValidationError("an ensuite room sleeps exactly one resident")
    if kind == "shared_room" and sleeps < 2:
        raise ValidationError("a shared room sleeps at least two residents")
    if kind == "pitch" and bedrooms != 0:
        raise ValidationError("a pitch has no bedrooms; guests bring their own")
    if kind in ("apartment", "lodge") and bedrooms < 1:
        raise ValidationError(f"a {kind} has at least one bedroom")
    code = v.require_code(code, "unit code")
    create_coded(
        db,
        actor,
        "stay_units",
        "stay_unit",
        "stay unit",
        {
            "code": code,
            "property_id": int(prop["id"]),
            "name": v.require_text(name, "unit name"),
            "unit_kind": kind,
            "sleeps": sleeps,
            "bedrooms": bedrooms,
            "bathrooms": bathrooms,
            "floor_label": v.optional_text(floor_label, "floor label", 60),
            "accessible": 1 if accessible else 0,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_unit(db, code)


def get_unit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _UNIT_SELECT, code, "stay unit")


def list_units(
    db: Database,
    property_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, UNIT_STATUSES)
    return list_select(
        db,
        _UNIT_SELECT,
        "x.code",
        limit,
        ("p.code", property_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_unit_status(db: Database, actor: str, code: str, status: str) -> Row:
    unit = get_unit(db, code)
    if status.strip().lower() == "retired":
        live = count_rows(
            db,
            "SELECT (SELECT COUNT(*) FROM stay_bookings"
            "         WHERE unit_id = ? AND status IN ('reserved', 'checked_in'))"
            "     + (SELECT COUNT(*) FROM stay_term_contracts"
            "         WHERE unit_id = ? AND status IN ('draft', 'active'))"
            "     + (SELECT COUNT(*) FROM stay_changeovers"
            "         WHERE unit_id = ? AND status IN ('scheduled', 'in_progress')) AS n",
            (unit["id"], unit["id"], unit["id"]),
        )
        if live:
            raise StateError(
                f"stay unit {code} still has {live} live booking, term or"
                " changeover row(s); settle them first"
            )
    move_status(db, actor, "stay_units", "stay_unit", "stay unit", unit, status, _UNIT_TRANSITIONS)
    return get_unit(db, code)


def require_active_unit(db: Database, code: str) -> Row:
    """The unit new occupancy or changeover work may target."""
    unit = get_unit(db, code)
    if unit["status"] != "active":
        raise StateError(f"stay unit {code} is {unit['status']}; only an active unit takes work")
    if unit["property_status"] != "active":
        raise StateError(
            f"stay property {unit['property_code']} is {unit['property_status']};"
            " only an active property takes work"
        )
    return unit
