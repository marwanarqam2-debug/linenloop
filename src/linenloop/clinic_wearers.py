"""Uniform wearers: who holds how many sets, and when they cycle.

Dental nurses, paramedics and carers each hold a personal uniform
allocation under the site's uniforms programme: a synthetic wearer
code (never a name), a role the site kind recognises, a size, the
sets issued and the exchange cycle in days. The due report is the
operational point -- a wearer whose last exchange plus cycle has
passed is wearing linen the laundry has not seen -- and recording
an exchange moves the cycle forward, never backward.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.clinic_common import WEARER_ROLES_BY_SITE, require_count, stamp, synthetic_code
from linenloop.clinic_programmes import require_active_programme
from linenloop.clinic_sites import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

WEARER_STATUSES = ("active", "suspended", "left")
_WEARER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
_WEARER_SELECT = (
    "SELECT x.*, s.code AS site_code, p.code AS programme_code"
    " FROM clinic_wearers x"
    " JOIN clinic_sites s ON s.id = x.site_id"
    " JOIN clinic_programmes p ON p.id = x.programme_id"
)


@mutation
def add_wearer(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    wearer_code: str,
    role: str,
    size_code: str,
    sets_issued: int,
    cycle_days: int,
    last_exchange_on: str,
) -> Row:
    code = v.require_code(code, "wearer record code")
    programme = require_active_programme(db, programme_code)
    if programme["programme_kind"] != "uniforms":
        raise ConflictError(
            f"programme {programme_code} is {programme['programme_kind']};"
            " wearers need a uniforms programme"
        )
    site = get_site(db, str(programme["site_code"]))
    wearer = synthetic_code(wearer_code, "wearer code")
    clash = db.query_one(
        "SELECT code FROM clinic_wearers WHERE programme_id = ? AND wearer_code = ?",
        (programme["id"], wearer),
    )
    if clash:
        raise ConflictError(f"wearer {wearer} already enrolled as {clash['code']}")
    create_coded(
        db,
        actor,
        "clinic_wearers",
        "clinic_wearer",
        "uniform wearer",
        {
            "code": code,
            "site_id": programme["site_id"],
            "programme_id": programme["id"],
            "wearer_code": wearer,
            "role": v.require_choice(role, WEARER_ROLES_BY_SITE[str(site["site_kind"])], "role"),
            "size_code": v.require_code(size_code, "size code"),
            "sets_issued": require_count(sets_issued, "sets issued", 1, 100),
            "cycle_days": require_count(cycle_days, "cycle days", 1, 90),
            "last_exchange_on": v.parse_date(last_exchange_on, "last exchange date").isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_wearer(db, code)


def get_wearer(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _WEARER_SELECT, code, "uniform wearer")


def list_wearers(
    db: Database, site_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, WEARER_STATUSES)
    site = v.require_code(site_code, "site code") if site_code else None
    return list_select(db, _WEARER_SELECT, "x.code", limit, ("s.code", site), ("x.status", cleaned))


@mutation
def set_wearer_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Move a wearer, or record a uniform exchange (``exchanged``)."""
    wearer = get_wearer(db, code)
    target = status.strip().lower()
    if target == "exchanged":
        if wearer["status"] != "active":
            raise ConflictError(f"uniform wearer {code} is {wearer['status']}, not active")
        day = v.parse_date(on, "exchange date") if on.strip() else None
        if day is None:
            raise ConflictError("recording a uniform exchange needs the exchange date")
        if day <= date.fromisoformat(str(wearer["last_exchange_on"])):
            raise ConflictError("a uniform exchange cannot predate the last one")
        db.execute(
            "UPDATE clinic_wearers SET last_exchange_on = ? WHERE id = ?",
            (day.isoformat(), wearer["id"]),
        )
        audit_row(
            db,
            actor,
            "clinic_wearer.exchange",
            "clinic_wearer",
            int(wearer["id"]),
            {"code": code, "on": day.isoformat()},
        )
        return get_wearer(db, code)
    move_status(
        db,
        actor,
        "clinic_wearers",
        "clinic_wearer",
        "uniform wearer",
        wearer,
        status,
        _WEARER_TRANSITIONS,
    )
    return get_wearer(db, code)


def due_wearers(
    db: Database, as_of: str, site_code: str | None = None, limit: int = 500
) -> list[Row]:
    """Active wearers whose uniform cycle has run out by ``as_of``."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(limit, "limit", 1, 10000)
    site = v.require_code(site_code, "site code") if site_code else None
    rows = db.query(
        f"{_WEARER_SELECT} WHERE x.status = 'active'"
        " AND (? IS NULL OR s.code = ?) ORDER BY x.code LIMIT ?",
        (site, site, limit),
    )
    due: list[Row] = []
    for row in rows:
        due_on = date.fromisoformat(str(row["last_exchange_on"])) + timedelta(
            days=int(row["cycle_days"])
        )
        if due_on <= day:
            row["due_on"] = due_on.isoformat()
            row["days_overdue"] = (day - due_on).days
            due.append(row)
    return due
