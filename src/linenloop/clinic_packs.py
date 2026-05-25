"""Sterile packs for minor operations, with shelf-life expiry.

A pack is sterilised on a date and expires a site-defined shelf
life later; that expiry is computed once, at creation, and never
quietly extended. Issuing an expired pack refuses, issuing needs
the synthetic reference of the procedure it serves, and a pack
under quarantine can only be destroyed -- it never returns to
sterile stock by a status flip, because re-sterilisation is a new
pack with a new expiry. The expiry sweep moves sterile packs past
their date to ``expired`` in one audited pass so the shelf never
quietly holds dead stock.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.clinic_common import PACK_KINDS_BY_SITE, optional_synthetic_code, stamp
from linenloop.clinic_programmes import require_active_programme
from linenloop.clinic_sites import get_site, get_unit
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

PACK_STATUSES = ("sterile", "issued", "used", "returned", "quarantined", "expired", "destroyed")
_PACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "sterile": ("issued", "quarantined", "expired"),
    "issued": ("used", "returned", "quarantined"),
    "used": (),
    "returned": (),
    "quarantined": ("destroyed",),
    "expired": ("destroyed",),
    "destroyed": (),
}
_PACK_SELECT = (
    "SELECT x.*, p.code AS programme_code, s.code AS site_code,"
    " u.code AS unit_code"
    " FROM clinic_packs x"
    " JOIN clinic_programmes p ON p.id = x.programme_id"
    " JOIN clinic_sites s ON s.id = p.site_id"
    " LEFT JOIN clinic_units u ON u.id = x.unit_id"
)


@mutation
def add_pack(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    pack_kind: str,
    sterilised_on: str,
    unit_code: str = "",
) -> Row:
    code = v.require_code(code, "pack code")
    programme = require_active_programme(db, programme_code)
    if programme["programme_kind"] != "sterile_packs":
        raise ConflictError(
            f"programme {programme_code} is {programme['programme_kind']};"
            " sterile packs need a sterile_packs programme"
        )
    site = get_site(db, str(programme["site_code"]))
    kind = v.require_choice(pack_kind, PACK_KINDS_BY_SITE[str(site["site_kind"])], "pack kind")
    sterilised = v.parse_date(sterilised_on, "sterilised date")
    unit_id: int | None = None
    if unit_code.strip():
        unit = get_unit(db, unit_code)
        if unit["site_id"] != programme["site_id"]:
            raise ConflictError(
                f"unit {unit_code} belongs to site {unit['site_code']}, not {site['code']}"
            )
        unit_id = int(unit["id"])
    expires = sterilised + timedelta(days=int(site["sterile_shelf_days"]))
    create_coded(
        db,
        actor,
        "clinic_packs",
        "clinic_pack",
        "sterile pack",
        {
            "code": code,
            "programme_id": programme["id"],
            "unit_id": unit_id,
            "pack_kind": kind,
            "sterilised_on": sterilised.isoformat(),
            "expires_on": expires.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_pack(db, code)


def get_pack(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PACK_SELECT, code, "sterile pack")


def list_packs(
    db: Database,
    programme_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PACK_STATUSES)
    programme = v.require_code(programme_code, "programme code") if programme_code else None
    return list_select(
        db,
        _PACK_SELECT,
        "x.expires_on, x.code",
        limit,
        ("p.code", programme),
        ("x.status", cleaned),
    )


@mutation
def move_pack(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str = "",
    reference_code: str = "",
) -> Row:
    pack = get_pack(db, code)
    target = v.require_choice(status, PACK_STATUSES, "pack status")
    extra: dict[str, object] = {}
    if target == "issued":
        issued = v.parse_date(on, "issued date") if on.strip() else None
        if issued is None:
            raise ConflictError("issuing a sterile pack needs the issued date")
        if issued < date.fromisoformat(str(pack["sterilised_on"])):
            raise ConflictError("a pack cannot be issued before it was sterilised")
        if issued > date.fromisoformat(str(pack["expires_on"])):
            raise StateError(
                f"sterile pack {code} expired on {pack['expires_on']}; it cannot be issued"
            )
        reference = optional_synthetic_code(reference_code, "procedure reference")
        if not reference:
            raise ConflictError("issuing a sterile pack needs a synthetic procedure reference")
        extra = {"issued_on": issued.isoformat(), "reference_code": reference}
    elif target == "expired":
        as_of = v.parse_date(on, "expiry date") if on.strip() else None
        if as_of is None or as_of <= date.fromisoformat(str(pack["expires_on"])):
            raise StateError(f"sterile pack {code} does not expire until {pack['expires_on']}")
    move_status(
        db,
        actor,
        "clinic_packs",
        "clinic_pack",
        "sterile pack",
        pack,
        target,
        _PACK_TRANSITIONS,
        extra=extra,
    )
    return get_pack(db, code)


def expiring_packs(
    db: Database, as_of: str, within_days: int = 7, limit: int = 500
) -> list[dict[str, object]]:
    """Sterile or issued packs expiring in the window, overdue included."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT x.code, p.code AS programme_code, s.code AS site_code,"
        " x.pack_kind, x.status, x.expires_on"
        " FROM clinic_packs x"
        " JOIN clinic_programmes p ON p.id = x.programme_id"
        " JOIN clinic_sites s ON s.id = p.site_id"
        " WHERE x.status IN ('sterile', 'issued')"
        " ORDER BY x.expires_on, x.code LIMIT ?",
        (limit,),
    )
    return v.within_expiry_window(rows, day, within_days)


@mutation
def expire_sweep(db: Database, actor: str, as_of: str) -> Row:
    """Expire every sterile pack past its shelf date, audited as one pass."""
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        "SELECT id, code FROM clinic_packs"
        " WHERE status = 'sterile' AND expires_on < ? ORDER BY code",
        (day.isoformat(),),
    )
    for row in rows:
        db.execute("UPDATE clinic_packs SET status = 'expired' WHERE id = ?", (row["id"],))
    audit_row(
        db,
        actor,
        "clinic_pack.expire_sweep",
        "clinic_pack",
        None,
        {"as_of": day.isoformat(), "expired": [str(row["code"]) for row in rows]},
    )
    return {
        "as_of": day.isoformat(),
        "expired_count": len(rows),
        "expired_codes": [str(row["code"]) for row in rows],
    }
