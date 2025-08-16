"""Site welfare units: cabins, towels and consumable servicing.

A welfare unit -- cabin, toilet block, shower, canteen, drying
room -- is serviced on a cadence: towels exchanged to par,
consumables restocked, a service charge per visit. The unit states
its cadence and per-service prices; recording a service snapshots
those prices onto the service row, advances the next due date by
the cadence, and leaves an overdue list that is a query, not a
memory. Servicing early is allowed and resets the cadence from the
service date; servicing before the last service is not.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.construction_common import (
    audit_row,
    create_row,
    fetch_coded,
    list_rows,
    require_cents,
    require_count,
    shift_days,
    stamp,
)
from linenloop.construction_sites import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError

WELFARE_KINDS = ("cabin", "toilet", "shower", "canteen", "drying")
UNIT_STATUSES = ("active", "removed")

_SELECT = (
    "SELECT x.*, s.code AS site_code FROM construction_welfare_units x"
    " JOIN construction_sites s ON s.id = x.site_id"
)
_SERVICE_SELECT = (
    "SELECT x.*, u.code AS unit_code FROM construction_welfare_services x"
    " JOIN construction_welfare_units u ON u.id = x.unit_id"
)


@mutation
def add_welfare_unit(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    kind: str,
    name: str,
    installed_on: str,
    *,
    capacity: int = 0,
    service_cadence_days: int = 7,
    towel_par: int = 0,
    consumable_cents_per_service: int = 0,
    service_cents: int = 0,
) -> Row:
    code = v.require_code(code, "welfare unit code")
    installed = v.parse_date(installed_on, "installation date")
    cadence = require_count(service_cadence_days, "service cadence days", 1, 90)
    site = get_site(db, site_code)
    if str(site["status"]) in ("completed", "closed"):
        raise ConflictError(f"construction site {site_code} is {site['status']}")
    create_row(
        db,
        actor,
        "construction_welfare_units",
        "construction_welfare_unit",
        "welfare unit",
        {
            "code": code,
            "site_id": int(site["id"]),
            "kind": v.require_choice(kind, WELFARE_KINDS, "welfare unit kind"),
            "name": v.require_text(name, "welfare unit name"),
            "capacity": require_count(capacity, "welfare capacity", 0, 10000),
            "service_cadence_days": cadence,
            "towel_par": require_count(towel_par, "towel par"),
            "consumable_cents_per_service": require_cents(
                consumable_cents_per_service, "consumable cents per service"
            ),
            "service_cents": require_cents(service_cents, "service cents"),
            "installed_on": installed.isoformat(),
            "next_service_on": shift_days(installed, cadence).isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_welfare_unit(db, code)


def get_welfare_unit(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "welfare unit")


def list_welfare_units(
    db: Database,
    status: str | None = None,
    site_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, UNIT_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.next_service_on, x.code",
        limit,
        ("x.status", cleaned),
        ("s.code", site_code or None),
    )


@mutation
def service_welfare_unit(
    db: Database,
    actor: str,
    code: str,
    unit_code: str,
    serviced_on: str,
    *,
    towels_exchanged: int = 0,
) -> Row:
    code = v.require_code(code, "welfare service code")
    day = v.parse_date(serviced_on, "service date")
    towels = require_count(towels_exchanged, "towels exchanged", 0)
    unit = get_welfare_unit(db, unit_code)
    if str(unit["status"]) != "active":
        raise ConflictError(f"welfare unit {unit_code} is {unit['status']}, not active")
    floor = str(unit["last_serviced_on"] or unit["installed_on"])
    if day < date.fromisoformat(floor):
        raise ValidationError(f"service date must not be before {floor}")
    consumables = int(unit["consumable_cents_per_service"])
    service = int(unit["service_cents"])
    next_due = shift_days(day, int(unit["service_cadence_days"]))
    create_row(
        db,
        actor,
        "construction_welfare_services",
        "construction_welfare_service",
        "welfare service",
        {
            "code": code,
            "unit_id": int(unit["id"]),
            "serviced_on": day.isoformat(),
            "towels_exchanged": towels,
            "consumables_cents": consumables,
            "service_cents": service,
            "total_cents": consumables + service,
            "next_service_on": next_due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE construction_welfare_units SET last_serviced_on = ?,"
        " next_service_on = ? WHERE id = ?",
        (day.isoformat(), next_due.isoformat(), unit["id"]),
    )
    audit_row(
        db,
        actor,
        "construction_welfare_unit.service",
        "construction_welfare_unit",
        int(unit["id"]),
        {
            "code": unit_code,
            "service": code,
            "towels_exchanged": towels,
            "total_cents": consumables + service,
        },
    )
    return fetch_coded(db, _SERVICE_SELECT, code, "welfare service")


def welfare_overdue(
    db: Database, as_of: str, site_code: str | None = None, limit: int = 500
) -> list[Row]:
    """Active units past their next service date, most overdue first."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        _SELECT + " WHERE x.status = 'active' AND x.next_service_on < ?"
        " AND (? IS NULL OR s.code = ?) ORDER BY x.next_service_on, x.code LIMIT ?",
        (day.isoformat(), site_code or None, site_code or None, limit),
    )
    for row in rows:
        row["days_overdue"] = (day - date.fromisoformat(str(row["next_service_on"]))).days
    return rows
