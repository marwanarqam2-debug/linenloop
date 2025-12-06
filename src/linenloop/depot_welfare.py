"""Locker and shower towel services.

A welfare service is the towel loop behind a depot's lockers and
showers: a stock of towels, a par level of clean towels that must
be on the shelf, a weekly charge per user and a replacement price
per towel. The depot must actually have the lockers or showers the
service kind names. A count records clean, soiled and in-use
towels on a day; what the three do not account for against stock
is missing and charges at replacement, and clean stock below par
states the replenishment the next wash cycle owes. Counts are
evidence, recorded as found -- a shortage is a result, not a
refusal -- but accounting for more towels than exist is refused,
because that count is simply wrong.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_common import (
    require_cents,
    require_count,
    stamp,
)
from linenloop.depot_sites import require_active_depot
from linenloop.errors import ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

SERVICE_KINDS = ("locker_towel", "shower_towel", "locker_shower")
WELFARE_STATUSES = ("draft", "active", "suspended", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT x.*, d.code AS depot_code FROM depot_welfare_services x"
    " JOIN depot_sites d ON d.id = x.depot_id"
)
_COUNT_SELECT = (
    "SELECT x.*, s.code AS service_code FROM depot_welfare_counts x"
    " JOIN depot_welfare_services s ON s.id = x.service_id"
)


@mutation
def add_service(
    db: Database,
    actor: str,
    code: str,
    depot_code: str,
    service_kind: str,
    name: str,
    towel_stock: int,
    towel_par: int,
    wash_cycle_days: int,
    weekly_charge_cents: int = 0,
    replacement_cents: int = 0,
) -> Row:
    kind = v.require_choice(service_kind, SERVICE_KINDS, "service kind")
    stock = require_count(towel_stock, "towel stock", 1)
    par = require_count(towel_par, "towel par", 1)
    if par > stock:
        raise ValidationError(
            f"towel par {par} exceeds towel stock {stock}; the shelf can never be full"
        )
    depot = require_active_depot(db, depot_code)
    if "locker" in kind and int(depot["locker_count"]) == 0:
        raise ValidationError(f"depot {depot_code} has no lockers for a {kind} service")
    if "shower" in kind and int(depot["shower_count"]) == 0:
        raise ValidationError(f"depot {depot_code} has no showers for a {kind} service")
    create_coded(
        db,
        actor,
        "depot_welfare_services",
        "depot_welfare_service",
        "welfare service",
        {
            "code": v.require_code(code, "welfare service code"),
            "depot_id": int(depot["id"]),
            "service_kind": kind,
            "name": v.require_text(name, "service name"),
            "towel_stock": stock,
            "towel_par": par,
            "weekly_charge_cents": require_cents(weekly_charge_cents, "weekly charge cents"),
            "replacement_cents": require_cents(replacement_cents, "replacement cents"),
            "wash_cycle_days": require_count(wash_cycle_days, "wash cycle days", 1, 31),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_service(db, code)


def service_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "welfare service")


def get_service(db: Database, code: str) -> Row:
    service = service_row(db, code)
    latest = db.query_one(
        "SELECT counted_on, clean_count, missing_count, replenish_count, result"
        " FROM depot_welfare_counts WHERE service_id = ?"
        " ORDER BY counted_on DESC, id DESC LIMIT 1",
        (service["id"],),
    )
    service["latest_count_on"] = str(latest["counted_on"]) if latest else ""
    service["latest_clean_count"] = int(latest["clean_count"]) if latest else 0
    service["latest_missing_count"] = int(latest["missing_count"]) if latest else 0
    service["latest_replenish_count"] = int(latest["replenish_count"]) if latest else 0
    service["latest_result"] = str(latest["result"]) if latest else ""
    return service


def list_services(
    db: Database, depot_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, WELFARE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "d.code, x.service_kind, x.code",
        limit,
        ("d.code", depot_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_service_status(db: Database, actor: str, code: str, status: str) -> Row:
    service = service_row(db, code)
    move_status(
        db,
        actor,
        "depot_welfare_services",
        "depot_welfare_service",
        "welfare service",
        service,
        status,
        _TRANSITIONS,
    )
    return get_service(db, code)


@mutation
def record_count(
    db: Database,
    actor: str,
    code: str,
    service_code: str,
    counted_on: str,
    clean_count: int,
    soiled_count: int = 0,
    in_use_count: int = 0,
) -> Row:
    day = v.parse_date(counted_on, "counted on").isoformat()
    clean = require_count(clean_count, "clean count")
    soiled = require_count(soiled_count, "soiled count")
    in_use = require_count(in_use_count, "in-use count")
    service = service_row(db, service_code)
    require_active_row(service, "welfare service", service_code)
    accounted = clean + soiled + in_use
    if accounted > int(service["towel_stock"]):
        raise ValidationError(
            f"count accounts for {accounted} towels against a stock of"
            f" {service['towel_stock']} on service {service_code}; recount"
        )
    missing = int(service["towel_stock"]) - accounted
    create_coded(
        db,
        actor,
        "depot_welfare_counts",
        "depot_welfare_count",
        "towel count",
        {
            "code": v.require_code(code, "towel count code"),
            "service_id": int(service["id"]),
            "counted_on": day,
            "clean_count": clean,
            "soiled_count": soiled,
            "in_use_count": in_use,
            "accounted_count": accounted,
            "missing_count": missing,
            "missing_charge_cents": missing * int(service["replacement_cents"]),
            "replenish_count": max(0, int(service["towel_par"]) - clean),
            "result": "shortage" if missing else "ok",
            "counted_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_count(db, code)


def get_count(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _COUNT_SELECT, code, "towel count")


def list_counts(
    db: Database,
    service_code: str | None = None,
    result: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, result, ("ok", "shortage"))
    return list_select(
        db,
        _COUNT_SELECT,
        "x.counted_on, x.code",
        limit,
        ("s.code", service_code or None),
        ("x.result", cleaned),
    )
