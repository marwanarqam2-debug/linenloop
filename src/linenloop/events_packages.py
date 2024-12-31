"""Event linen packages: what a venue kind gets per hundred people.

A package is a standing recipe -- so many towels, sheets or
tablecloths per 100 attendees, at a stated unit rental and unit
deposit -- for named venue kinds only. A booking snapshots the
recipe at its expected attendance: quantities round up (a festival
of 250 does not get two and a half towels per hundred, it gets the
ceiling), rental and deposit are exact integer cents, and the
package's deposit buffer, in basis points, is applied once to the
line-deposit sum, also rounding up, so the required hold never
understates the risk it covers.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.events_common import (
    audit,
    ceil_div,
    create_row,
    get_row,
    insert_child_row,
    kinds_text,
    parse_kinds,
    require_cents,
    require_count,
    stamp,
)
from linenloop.items import get_item
from linenloop.records import check_transition, record_status_change

_SELECT = "SELECT x.* FROM events_packages x"
STATUSES = ("active", "retired")
_TRANSITIONS = {"active": ("retired",), "retired": ()}


@mutation
def add_package(
    db: Database,
    actor: str,
    code: str,
    name: str,
    venue_kinds: str,
    min_attendance: int = 1,
    deposit_buffer_bps: int = 0,
) -> Row:
    """Define a package for explicit venue kinds; no silent coverage."""
    code = v.require_code(code, "package code")
    kinds = parse_kinds(venue_kinds)
    create_row(
        db,
        actor,
        "events_packages",
        "events_package",
        "package",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "venue_kinds": kinds_text(kinds),
            "min_attendance": require_count(min_attendance, "minimum attendance", 1),
            "deposit_buffer_bps": v.require_strict_int(
                deposit_buffer_bps, "deposit buffer bps", 0, BPS_WHOLE
            ),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "venue_kinds": kinds_text(kinds)},
    )
    return get_package(db, code)


def package_lines(db: Database, package_id: int) -> list[Row]:
    return db.query(
        "SELECT l.*, i.code AS item_code, i.category AS item_category,"
        " i.replacement_cents AS item_replacement_cents"
        " FROM events_package_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.package_id = ? ORDER BY i.code",
        (package_id,),
    )


def get_package(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "package")
    row["venue_kind_list"] = str(row["venue_kinds"]).split(",")
    row["lines"] = package_lines(db, int(row["id"]))
    return row


def list_packages(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    return db.query(
        "SELECT x.*, COUNT(l.id) AS line_count FROM events_packages x"
        " LEFT JOIN events_package_lines l ON l.package_id = x.id"
        " WHERE (? IS NULL OR x.status = ?) GROUP BY x.id ORDER BY x.code LIMIT ?",
        (cleaned, cleaned, limit),
    )


@mutation
def add_package_line(
    db: Database,
    actor: str,
    package_code: str,
    item_code: str,
    qty_per_100: int,
    unit_rental_cents: int,
    unit_deposit_cents: int,
) -> Row:
    """Add one recipe line; retired items and duplicate lines refuse."""
    package = get_package(db, package_code)
    if package["status"] != "active":
        raise StateError(f"package {package_code} is retired; lines belong on an active package")
    item = get_item(db, item_code)
    if item["status"] != "active":
        raise StateError(f"item {item_code} is retired; it cannot join an event package")
    if any(line["item_code"] == item_code for line in package["lines"]):
        raise ConflictError(f"package {package_code} already carries item {item_code}")
    insert_child_row(
        db,
        "events_package_lines",
        {
            "package_id": package["id"],
            "item_id": item["id"],
            "qty_per_100": require_count(qty_per_100, "quantity per 100", 1),
            "unit_rental_cents": require_cents(unit_rental_cents, "unit rental", 0),
            "unit_deposit_cents": require_cents(unit_deposit_cents, "unit deposit", 0),
        },
    )
    audit(
        db,
        actor,
        "events_package.line_add",
        "events_package",
        int(package["id"]),
        {"code": package_code, "item": item_code},
    )
    return get_package(db, package_code)


@mutation
def retire_package(db: Database, actor: str, code: str) -> Row:
    row = get_package(db, code)
    check_transition(str(row["status"]), "retired", _TRANSITIONS, "package", code)
    record_status_change(db, actor, "events_packages", "events_package", code, row, "retired")
    return get_package(db, code)


def quote_package(
    db: Database, package_code: str, attendance: int, venue_kind: str = ""
) -> dict[str, object]:
    """Price a package at an attendance, exactly, without storing it.

    Quantities ceil per line; the deposit buffer ceils once on the
    line-deposit sum. Attendance below the package minimum, or a
    venue kind the package does not serve, is refused rather than
    quoted at a number nobody would honour.
    """
    package = get_package(db, package_code)
    attendance = require_count(attendance, "attendance", 1)
    if attendance < int(package["min_attendance"]):
        raise StateError(
            f"package {package_code} needs at least {package['min_attendance']} attendees;"
            f" {attendance} is below its minimum"
        )
    if venue_kind:
        kind = v.require_choice(venue_kind, tuple(package["venue_kind_list"]), "venue kind")
    else:
        kind = ""
    if not package["lines"]:
        raise StateError(f"package {package_code} has no lines; nothing to quote")
    lines: list[dict[str, object]] = []
    rental_total = 0
    deposit_lines = 0
    pieces = 0
    for line in package["lines"]:
        qty = ceil_div(attendance * int(line["qty_per_100"]), 100)
        rental = qty * int(line["unit_rental_cents"])
        deposit = qty * int(line["unit_deposit_cents"])
        rental_total += rental
        deposit_lines += deposit
        pieces += qty
        lines.append(
            {
                "item_code": line["item_code"],
                "qty_per_100": line["qty_per_100"],
                "planned_qty": qty,
                "unit_rental_cents": line["unit_rental_cents"],
                "unit_deposit_cents": line["unit_deposit_cents"],
                "unit_replacement_cents": line["item_replacement_cents"],
                "rental_cents": rental,
                "deposit_cents": deposit,
            }
        )
    buffer_bps = int(package["deposit_buffer_bps"])
    deposit_required = ceil_div(deposit_lines * (BPS_WHOLE + buffer_bps), BPS_WHOLE)
    return {
        "package_code": package_code,
        "venue_kind": kind,
        "attendance": attendance,
        "pieces": pieces,
        "lines": lines,
        "rental_total_cents": rental_total,
        "deposit_lines_cents": deposit_lines,
        "deposit_buffer_bps": buffer_bps,
        "deposit_required_cents": deposit_required,
    }
