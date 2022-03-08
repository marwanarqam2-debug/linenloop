"""Customer sites: the physical locations a customer rents linen for.

A hotel group is one customer with many sites; contracts, deliveries and
routes attach to a site, while billing and credit stay with the customer.
Each site carries the operational detail a driver needs: address, access
notes, a delivery window, and optional coordinates for route ordering.
Site codes are unique per customer, not globally, because customers name
their own sites ("north", "annex") without coordinating with each other.
"""

from __future__ import annotations

from linenloop.customers import get_customer
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.validation import (
    optional_text,
    require_choice,
    require_code,
    require_coordinate,
    require_int,
    require_text,
    require_time,
)

SITE_STATUSES = ("active", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("closed",),
    # A closed site can reopen: sites close for refurbishment and return,
    # unlike customers whose closure settles accounts terminally.
    "closed": ("active",),
}


def add_site(
    db: Database,
    actor: str,
    customer_code: str,
    code: str,
    name: str,
    address: str = "",
    access_notes: str = "",
    window_start: str = "",
    window_end: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "site code")
    start = require_time(window_start, "window start") if window_start else ""
    end = require_time(window_end, "window end") if window_end else ""
    if bool(start) != bool(end):
        raise ValidationError("delivery window needs both a start and an end, or neither")
    if start and end <= start:
        raise ValidationError("delivery window end must be after its start")
    if (latitude is None) != (longitude is None):
        raise ValidationError("coordinates need both latitude and longitude, or neither")
    lat = require_coordinate(latitude, "latitude", -90.0, 90.0) if latitude is not None else None
    lon = (
        require_coordinate(longitude, "longitude", -180.0, 180.0) if longitude is not None else None
    )
    with db.write():
        customer = get_customer(db, customer_code)
        if customer["status"] == "closed":
            raise StateError(f"customer {customer_code} is closed")
        if db.query_one(
            "SELECT id FROM customer_sites WHERE customer_id = ? AND code = ?",
            (customer["id"], code),
        ):
            raise ConflictError(f"site code already exists for {customer_code}: {code}")
        cursor = db.execute(
            "INSERT INTO customer_sites (customer_id, code, name, address, access_notes,"
            " window_start, window_end, latitude, longitude, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                customer["id"],
                code,
                require_text(name, "name"),
                optional_text(address, "address"),
                optional_text(access_notes, "access notes"),
                start,
                end,
                lat,
                lon,
                utc_now(),
            ),
        )
        site_id = int(cursor.lastrowid or 0)
        db.audit(
            actor, "site.add", "customer_site", site_id, {"customer": customer_code, "code": code}
        )
    return get_site(db, customer_code, code)


def get_site(db: Database, customer_code: str, code: str) -> Row:
    row = db.query_one(
        "SELECT s.*, cu.code AS customer_code FROM customer_sites s"
        " JOIN customers cu ON cu.id = s.customer_id"
        " WHERE cu.code = ? AND s.code = ?",
        (require_code(customer_code, "customer code"), require_code(code, "site code")),
    )
    if row is None:
        raise NotFoundError(f"no such site: {customer_code}/{code}")
    return row


def list_sites(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, SITE_STATUSES, "status")
    return db.query(
        "SELECT s.*, cu.code AS customer_code FROM customer_sites s"
        " JOIN customers cu ON cu.id = s.customer_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR s.status = ?)"
        " ORDER BY cu.code, s.code LIMIT ?",
        (customer_code, customer_code, status, status, limit),
    )


def set_site_status(db: Database, actor: str, customer_code: str, code: str, status: str) -> Row:
    actor = require_actor(actor)
    status = require_choice(status, SITE_STATUSES, "status")
    with db.write():
        site = get_site(db, customer_code, code)
        current = str(site["status"])
        if status not in _TRANSITIONS[current]:
            raise StateError(f"site {customer_code}/{code} cannot move from {current} to {status}")
        if status == "closed":
            active = db.query_one(
                "SELECT COUNT(*) AS n FROM contracts WHERE site_id = ? AND status = 'active'",
                (site["id"],),
            )
            if active and int(active["n"]) > 0:
                raise ConflictError(
                    f"site {customer_code}/{code} has {active['n']} active contract(s);"
                    " pause or end them before closing the site"
                )
        db.execute("UPDATE customer_sites SET status = ? WHERE id = ?", (status, site["id"]))
        db.audit(
            actor,
            "site.status",
            "customer_site",
            int(site["id"]),
            {"customer": customer_code, "code": code, "from": current, "to": status},
        )
    return get_site(db, customer_code, code)


def require_active_site(db: Database, customer_code: str, code: str) -> Row:
    """Resolve a site for new work, refusing closed sites."""
    site = get_site(db, customer_code, code)
    if site["status"] != "active":
        raise StateError(f"site {customer_code}/{code} is {site['status']}")
    return site
