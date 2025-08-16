"""Sites, crews and worker codes: who the workwear programme serves.

A construction site belongs to a customer (the builder), is served
by a plant, and states its phase, default soil class and exchange
cadence -- the promise that issued garments come back within so
many days. Crews are the trades on the site with a headcount, the
driver a site charge is later apportioned by. Workers are known by
worker code, not by a payroll record: the code is what a garment
issue is booked against, and the PPE profile says which soil
classes that worker may be issued for.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.construction_common import (
    PHASES,
    PPE_PROFILES,
    TRADES,
    create_row,
    customer_row,
    fetch_coded,
    list_rows,
    move_status,
    plant_row,
    require_count,
    require_soil,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError

SITE_STATUSES = ("draft", "active", "suspended", "completed", "closed")
_SITE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "completed"),
    "suspended": ("active", "completed"),
    "completed": ("closed",),
    "closed": (),
}

_SITE_SELECT = (
    "SELECT x.*, cu.code AS customer_code, p.code AS plant_code,"
    " (SELECT COUNT(*) FROM construction_crews c WHERE c.site_id = x.id"
    "  AND c.status = 'active') AS crew_count,"
    " (SELECT COALESCE(SUM(headcount), 0) FROM construction_crews c"
    "  WHERE c.site_id = x.id AND c.status = 'active') AS headcount"
    " FROM construction_sites x JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN plants p ON p.id = x.plant_id"
)
_CREW_SELECT = (
    "SELECT x.*, s.code AS site_code,"
    " (SELECT COUNT(*) FROM construction_workers w WHERE w.crew_id = x.id"
    "  AND w.status = 'active') AS worker_count"
    " FROM construction_crews x JOIN construction_sites s ON s.id = x.site_id"
)
_WORKER_SELECT = (
    "SELECT x.*, c.code AS crew_code, c.trade AS trade, s.code AS site_code"
    " FROM construction_workers x"
    " JOIN construction_crews c ON c.id = x.crew_id"
    " JOIN construction_sites s ON s.id = c.site_id"
)


@mutation
def add_site(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    name: str,
    starts_on: str,
    *,
    plant_code: str = "",
    phase: str = "structure",
    soil_class: str = "standard",
    exchange_cadence_days: int = 7,
    ends_on: str = "",
) -> Row:
    code = v.require_code(code, "site code")
    starts = v.parse_date(starts_on, "site start date")
    ends = v.parse_date(ends_on, "site end date") if ends_on else None
    if ends is not None and ends < starts:
        raise ValidationError("site end date must not be before its start date")
    cadence = require_count(exchange_cadence_days, "exchange cadence days", 1, 90)
    customer = customer_row(db, customer_code)
    plant_id = int(plant_row(db, plant_code)["id"]) if plant_code else None
    create_row(
        db,
        actor,
        "construction_sites",
        "construction_site",
        "construction site",
        {
            "code": code,
            "customer_id": int(customer["id"]),
            "plant_id": plant_id,
            "name": v.require_text(name, "site name"),
            "phase": v.require_choice(phase, PHASES, "site phase"),
            "soil_class": require_soil(soil_class),
            "exchange_cadence_days": cadence,
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat() if ends else "",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_site(db, code)


def get_site(db: Database, code: str) -> Row:
    return fetch_coded(db, _SITE_SELECT, code, "construction site")


def list_sites(
    db: Database,
    status: str | None = None,
    customer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SITE_STATUSES)
    return list_rows(
        db,
        _SITE_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("cu.code", customer_code or None),
    )


@mutation
def set_site_status(db: Database, actor: str, code: str, status: str) -> Row:
    site = get_site(db, code)
    if status == "completed":
        open_issues = db.query_one(
            "SELECT COUNT(*) AS n FROM construction_garment_issues gi"
            " JOIN construction_workers w ON w.id = gi.worker_id"
            " JOIN construction_crews c ON c.id = w.crew_id"
            " WHERE c.site_id = ? AND gi.status IN ('issued', 'partial')",
            (site["id"],),
        )
        if open_issues and int(open_issues["n"]):
            raise StateError(
                f"construction site {code} still has {open_issues['n']} open"
                " garment issue(s); it cannot complete"
            )
    move_status(
        db,
        actor,
        "construction_sites",
        "construction_site",
        "construction site",
        site,
        status,
        _SITE_TRANSITIONS,
    )
    return get_site(db, code)


@mutation
def add_crew(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    trade: str,
    name: str,
    headcount: int,
) -> Row:
    code = v.require_code(code, "crew code")
    site = get_site(db, site_code)
    if str(site["status"]) in ("completed", "closed"):
        raise StateError(f"construction site {site_code} is {site['status']}; no new crews")
    create_row(
        db,
        actor,
        "construction_crews",
        "construction_crew",
        "crew",
        {
            "code": code,
            "site_id": int(site["id"]),
            "trade": v.require_choice(trade, TRADES, "trade"),
            "name": v.require_text(name, "crew name"),
            "headcount": require_count(headcount, "crew headcount", 1, 10000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_crew(db, code)


def get_crew(db: Database, code: str) -> Row:
    return fetch_coded(db, _CREW_SELECT, code, "crew")


def list_crews(db: Database, site_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(db, _CREW_SELECT, "x.code", limit, ("s.code", site_code or None))


@mutation
def add_worker(
    db: Database,
    actor: str,
    code: str,
    crew_code: str,
    name: str,
    *,
    garment_size: str = "",
    ppe_profile: str = "standard",
) -> Row:
    code = v.require_code(code, "worker code")
    crew = get_crew(db, crew_code)
    create_row(
        db,
        actor,
        "construction_workers",
        "construction_worker",
        "worker",
        {
            "code": code,
            "crew_id": int(crew["id"]),
            "name": v.require_text(name, "worker name"),
            "garment_size": v.optional_text(garment_size, "garment size", 20),
            "ppe_profile": v.require_choice(ppe_profile, PPE_PROFILES, "PPE profile"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_worker(db, code)


def get_worker(db: Database, code: str) -> Row:
    return fetch_coded(db, _WORKER_SELECT, code, "worker")


def list_workers(db: Database, crew_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(db, _WORKER_SELECT, "x.code", limit, ("c.code", crew_code or None))
