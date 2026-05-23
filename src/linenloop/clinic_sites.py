"""Clinic sites and their units: practices, stations, agencies.

A site is one customer location of a kind the compatibility matrix
understands -- dental or veterinary practice, ambulance station,
care-at-home agency -- carrying the capacity that kind is measured
in (chairs, vehicles, carers), its decontamination turnaround SLA
in hours and the sterile-pack shelf life in days. Units are the
points stock actually sits: a dental chair, a vet surgery, an
ambulance, a client home. Client and vehicle references are
synthetic codes only. Closing a site refuses while programmes are
live or quarantine is open, because that history must stay
explainable; retiring a unit refuses while stock is outstanding
on it or sterile packs are assigned to it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.clinic_common import (
    SITE_KINDS,
    UNIT_KINDS_BY_SITE,
    require_count,
    stamp,
    synthetic_code,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

SITE_STATUSES = ("active", "paused", "closed")
UNIT_STATUSES = ("active", "maintenance", "retired")
_SITE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "closed"),
    "paused": ("active", "closed"),
    "closed": (),
}
_UNIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
_SITE_SELECT = "SELECT x.* FROM clinic_sites x"
_UNIT_SELECT = (
    "SELECT x.*, s.code AS site_code, s.site_kind AS site_kind"
    " FROM clinic_units x JOIN clinic_sites s ON s.id = x.site_id"
)
# The capacity each site kind is measured in; the others may still
# be recorded (a practice with a delivery van) but never substitute.
_REQUIRED_CAPACITY = {
    "dental": "chairs",
    "vet": "chairs",
    "ambulance": "vehicles",
    "care_home": "carers",
}


@mutation
def add_site(
    db: Database,
    actor: str,
    code: str,
    name: str,
    site_kind: str,
    customer_code: str,
    chairs: int = 0,
    vehicles: int = 0,
    carers: int = 0,
    decon_sla_hours: int = 24,
    sterile_shelf_days: int = 30,
) -> Row:
    code = v.require_code(code, "site code")
    kind = v.require_choice(site_kind, SITE_KINDS, "site kind")
    capacities = {
        "chairs": require_count(chairs, "chairs", 0, 10000),
        "vehicles": require_count(vehicles, "vehicles", 0, 10000),
        "carers": require_count(carers, "carers", 0, 100000),
    }
    required = _REQUIRED_CAPACITY[kind]
    if capacities[required] < 1:
        raise ConflictError(f"a {kind} site needs at least one of {required}")
    create_coded(
        db,
        actor,
        "clinic_sites",
        "clinic_site",
        "clinic site",
        {
            "code": code,
            "name": v.require_text(name, "site name"),
            "site_kind": kind,
            "customer_code": v.require_code(customer_code, "customer code"),
            **capacities,
            "decon_sla_hours": require_count(decon_sla_hours, "decon SLA hours", 1, 720),
            "sterile_shelf_days": require_count(sterile_shelf_days, "sterile shelf days", 1, 365),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_site(db, code)


def get_site(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SITE_SELECT, code, "clinic site")


def list_sites(
    db: Database, status: str | None = None, site_kind: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SITE_STATUSES)
    kind = v.require_choice(site_kind, SITE_KINDS, "site kind") if site_kind else None
    return list_select(
        db, _SITE_SELECT, "x.code", limit, ("x.status", cleaned), ("x.site_kind", kind)
    )


@mutation
def set_site_status(db: Database, actor: str, code: str, status: str) -> Row:
    site = get_site(db, code)
    if status.strip().lower() == "closed":
        live = db.query_one(
            "SELECT (SELECT COUNT(*) FROM clinic_programmes"
            "        WHERE site_id = ? AND status IN ('draft', 'active', 'paused'))"
            "     + (SELECT COUNT(*) FROM clinic_quarantines q"
            "        JOIN clinic_programmes p ON p.id = q.programme_id"
            "        WHERE p.site_id = ? AND q.status IN ('quarantined', 'decon')) AS n",
            (site["id"], site["id"]),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"clinic site {code} still has {live['n']} live programme(s)"
                " or open quarantine case(s); end or clear them first"
            )
    move_status(
        db, actor, "clinic_sites", "clinic_site", "clinic site", site, status, _SITE_TRANSITIONS
    )
    return get_site(db, code)


def require_active_site(db: Database, code: str) -> Row:
    """The site new work may attach to, or a loud refusal."""
    site = get_site(db, code)
    if site["status"] != "active":
        raise StateError(f"clinic site {code} is {site['status']}; only an active site takes work")
    return site


@mutation
def add_unit(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    unit_kind: str,
    ref_code: str,
    capacity_pieces: int,
) -> Row:
    code = v.require_code(code, "unit code")
    site = require_active_site(db, site_code)
    kind = v.require_choice(unit_kind, UNIT_KINDS_BY_SITE[str(site["site_kind"])], "unit kind")
    ref = synthetic_code(ref_code, "unit reference")
    clash = db.query_one(
        "SELECT code FROM clinic_units WHERE site_id = ? AND ref_code = ?",
        (site["id"], ref),
    )
    if clash:
        raise ConflictError(f"unit reference {ref} already used by {clash['code']} at this site")
    create_coded(
        db,
        actor,
        "clinic_units",
        "clinic_unit",
        "clinic unit",
        {
            "code": code,
            "site_id": site["id"],
            "unit_kind": kind,
            "ref_code": ref,
            "capacity_pieces": require_count(capacity_pieces, "capacity pieces", 1, 100000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_unit(db, code)


def get_unit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _UNIT_SELECT, code, "clinic unit")


def list_units(
    db: Database, site_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, UNIT_STATUSES)
    site = v.require_code(site_code, "site code") if site_code else None
    return list_select(db, _UNIT_SELECT, "x.code", limit, ("s.code", site), ("x.status", cleaned))


@mutation
def set_unit_status(db: Database, actor: str, code: str, status: str) -> Row:
    unit = get_unit(db, code)
    if status.strip().lower() == "retired":
        held = db.query_one(
            "SELECT COALESCE(SUM(delivered_qty - collected_qty), 0) AS net,"
            " (SELECT COUNT(*) FROM clinic_packs"
            "  WHERE unit_id = ? AND status IN ('sterile', 'issued')) AS packs"
            " FROM clinic_exchanges WHERE unit_id = ?",
            (unit["id"], unit["id"]),
        )
        if held and (int(held["net"]) != 0 or int(held["packs"]) > 0):
            raise StateError(
                f"clinic unit {code} still holds {held['net']} outstanding piece(s)"
                f" and {held['packs']} live sterile pack(s); clear them first"
            )
    move_status(
        db, actor, "clinic_units", "clinic_unit", "clinic unit", unit, status, _UNIT_TRANSITIONS
    )
    return get_unit(db, code)


def site_detail(db: Database, code: str) -> Row:
    """One site with unit, programme and open-quarantine counts."""
    site = get_site(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM clinic_units"
        "  WHERE site_id = ? AND status = 'active') AS active_units,"
        " (SELECT COUNT(*) FROM clinic_programmes"
        "  WHERE site_id = ? AND status = 'active') AS active_programmes,"
        " (SELECT COUNT(*) FROM clinic_quarantines q"
        "  JOIN clinic_programmes p ON p.id = q.programme_id"
        "  WHERE p.site_id = ? AND q.status IN ('quarantined', 'decon'))"
        "  AS open_quarantines,"
        " (SELECT COUNT(*) FROM clinic_wearers"
        "  WHERE site_id = ? AND status = 'active') AS active_wearers",
        (site["id"], site["id"], site["id"], site["id"]),
    )
    site.update(counts or {})
    return site
