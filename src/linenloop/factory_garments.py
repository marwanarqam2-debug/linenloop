"""Individual garments and their wash life.

A garment belongs to one programme and must match it exactly: a
paint programme's garments carry its contamination class, an ESD
programme's garments are ESD-rated, and neither claim may be made
under a programme that does not impose it -- a lint-free or
dissipative label the programme never required is how the wrong
fabric reaches a booth. Wash life is counted, not estimated: each
return through the laundry increments the count, and reaching
``max_washes`` retires the garment, because a coverall washed past
its rated life is neither lint-free nor dissipative whatever its
label says.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.factory_common import (
    CONTAMINATION_CLASSES,
    require_cents,
    require_count,
    stamp,
)
from linenloop.factory_programmes import GARMENT_KINDS, get_programme
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

GARMENT_STATUSES = (
    "in_stock",
    "issued",
    "in_laundry",
    "quarantined",
    "repair",
    "retired",
    "lost",
)
# Manual moves only: issued/lost are reached through issue records,
# never by relabelling a garment behind the issue ledger's back.
_GARMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "in_stock": ("in_laundry", "quarantined", "repair", "retired"),
    "issued": ("quarantined",),
    "in_laundry": ("in_stock", "quarantined", "retired"),
    "quarantined": ("in_stock", "in_laundry", "repair", "retired"),
    "repair": ("in_stock", "in_laundry", "retired"),
    "retired": (),
    "lost": (),
}

_SELECT = (
    "SELECT x.*, p.code AS programme_code, p.role_code AS role_code,"
    " p.plant_id AS plant_id, pl.code AS plant_code FROM factory_garments x"
    " JOIN factory_programmes p ON p.id = x.programme_id"
    " JOIN factory_plants pl ON pl.id = p.plant_id"
)


@mutation
def add_garment(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    size_code: str,
    garment_kind: str = "",
    contamination_class: str = "none",
    esd_rated: bool = False,
    max_washes: int = 50,
    replacement_cents: int = 0,
) -> Row:
    code = v.require_code(code, "garment code")
    programme = get_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(
            f"programme {programme_code} is {programme['status']}; garments need it active"
        )
    kind = (
        v.require_choice(garment_kind, GARMENT_KINDS, "garment kind")
        if garment_kind.strip()
        else str(programme["garment_kind"])
    )
    if kind != programme["garment_kind"]:
        raise ValidationError(
            f"programme {programme_code} dresses workers in {programme['garment_kind']}, not {kind}"
        )
    klass = v.require_choice(contamination_class, CONTAMINATION_CLASSES, "contamination class")
    if klass != programme["paint_class"]:
        raise ValidationError(
            f"programme {programme_code} requires contamination class"
            f" {programme['paint_class']}, not {klass}"
        )
    if bool(esd_rated) != bool(programme["requires_esd"]):
        raise ValidationError(
            f"programme {programme_code} {'requires' if programme['requires_esd'] else 'forbids'}"
            " ESD-rated garments"
        )
    create_coded(
        db,
        actor,
        "factory_garments",
        "factory_garment",
        "garment",
        {
            "code": code,
            "programme_id": int(programme["id"]),
            "garment_kind": kind,
            "size_code": v.require_code(size_code, "size code"),
            "contamination_class": klass,
            "esd_rated": 1 if esd_rated else 0,
            "max_washes": require_count(max_washes, "maximum washes", 1, 1000),
            "replacement_cents": require_cents(replacement_cents, "replacement cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_garment(db, code)


def get_garment(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "garment")


def garment_detail(db: Database, code: str) -> Row:
    """One garment with its issue and ESD history and washes left."""
    garment = get_garment(db, code)
    garment["washes_left"] = int(garment["max_washes"]) - int(garment["wash_count"])
    garment["issues"] = db.query(
        "SELECT i.*, w.code AS worker_code FROM factory_issues i"
        " JOIN factory_workers w ON w.id = i.worker_id"
        " WHERE i.garment_id = ? ORDER BY i.issued_on, i.id",
        (garment["id"],),
    )
    garment["esd_tests"] = db.query(
        "SELECT * FROM factory_esd_tests WHERE garment_id = ? ORDER BY tested_on, id",
        (garment["id"],),
    )
    return garment


def list_garments(
    db: Database, programme_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, GARMENT_STATUSES)
    return list_select(
        db, _SELECT, "x.code", limit, ("p.code", programme_code or None), ("x.status", cleaned)
    )


@mutation
def set_garment_status(db: Database, actor: str, code: str, status: str) -> Row:
    garment = get_garment(db, code)
    move_status(
        db,
        actor,
        "factory_garments",
        "factory_garment",
        "garment",
        garment,
        status,
        _GARMENT_TRANSITIONS,
    )
    return get_garment(db, code)


def record_wash(db: Database, garment: Row) -> str:
    """Count one laundry cycle; retire at the rated wash life.

    Returns the garment's resulting status. The caller owns the
    audit entry, as the wash is part of its mutation.
    """
    washes = int(garment["wash_count"]) + 1
    status = "retired" if washes >= int(garment["max_washes"]) else "in_laundry"
    db.execute(
        "UPDATE factory_garments SET wash_count = ?, status = ? WHERE id = ?",
        (washes, status, garment["id"]),
    )
    return status
