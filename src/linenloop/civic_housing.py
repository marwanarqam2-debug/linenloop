"""Social housing linen programmes: the landlord's service.

A programme is a landlord's linen service over a stock of homes:
a unit price for a tenancy pack (the linen a new tenant moves in
with) and a unit price for a void turnaround (the linen service
that makes an empty home ready to relet), both snapshotted onto
each void and pack so repricing the programme never rewrites
history. The void and tenancy-pack records themselves live in
:mod:`linenloop.civic_voids`; the programme's charged total, packs
issued and voids completed are recomputed from those records,
never typed in.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    reference_code,
    require_cents,
    require_count,
    stamp,
)
from linenloop.civic_frameworks import optional_framework_id
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import create_coded, fetch_coded_row, list_child_rows, move_status, sum_query

PROGRAMME_STATUSES = ("draft", "active", "completed", "cancelled")
_PROGRAMME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, f.code AS framework_code FROM civic_housing_programmes x"
    " LEFT JOIN civic_frameworks f ON f.id = x.framework_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    landlord_code: str,
    starts_on: str,
    ends_on: str,
    homes_count: int,
    pack_unit_cents: int = 0,
    void_unit_cents: int = 0,
    framework_code: str = "",
) -> Row:
    code = v.require_code(code, "housing programme code")
    start, end = v.parse_period(starts_on, ends_on)
    create_coded(
        db,
        actor,
        "civic_housing_programmes",
        "civic_housing_programme",
        "housing programme",
        {
            "code": code,
            "name": v.require_text(name, "programme name"),
            "landlord_code": reference_code(landlord_code, "landlord code"),
            "framework_id": optional_framework_id(db, framework_code),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "homes_count": require_count(homes_count, "homes count", 1),
            "pack_unit_cents": require_cents(pack_unit_cents, "pack unit cents"),
            "void_unit_cents": require_cents(void_unit_cents, "void unit cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def programme_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "housing programme")


def get_programme(db: Database, code: str) -> Row:
    programme = programme_row(db, code)
    programme["voids"] = list_child_rows(
        db, "civic_voids", "programme_id", int(programme["id"]), 10000
    )
    programme["packs"] = list_child_rows(
        db, "civic_tenancy_packs", "programme_id", int(programme["id"]), 10000
    )
    return programme


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = programme_row(db, code)
    if status.strip().lower() == "cancelled" and (
        int(programme["charged_cents"]) > 0 or int(programme["packs_issued"]) > 0
    ):
        raise ConflictError(
            f"programme {code} has charged {programme['charged_cents']} cents;"
            " complete it instead of cancelling"
        )
    move_status(
        db,
        actor,
        "civic_housing_programmes",
        "civic_housing_programme",
        "housing programme",
        programme,
        status,
        _PROGRAMME_TRANSITIONS,
    )
    return get_programme(db, code)


def require_active_programme(db: Database, code: str) -> Row:
    programme = programme_row(db, code)
    if programme["status"] != "active":
        raise StateError(
            f"housing programme {code} is {programme['status']};"
            " voids and packs need an active programme"
        )
    return programme


def recompute_programme(db: Database, programme_id: int) -> None:
    """Charged, packs and voids are record sums, never typed in."""
    void_charges = sum_query(
        db,
        "SELECT COALESCE(SUM(charge_cents), 0) AS total FROM civic_voids"
        " WHERE programme_id = ? AND status IN ('ready', 'relet')",
        (programme_id,),
    )
    pack_charges = sum_query(
        db,
        "SELECT COALESCE(SUM(charge_cents - refund_cents), 0) AS total"
        " FROM civic_tenancy_packs WHERE programme_id = ?",
        (programme_id,),
    )
    counts = db.query_one(
        "SELECT (SELECT COUNT(*) FROM civic_tenancy_packs WHERE programme_id = ?)"
        " AS packs, (SELECT COUNT(*) FROM civic_voids WHERE programme_id = ?"
        " AND status IN ('ready', 'relet')) AS voids",
        (programme_id, programme_id),
    ) or {"packs": 0, "voids": 0}
    db.execute(
        "UPDATE civic_housing_programmes SET charged_cents = ?, packs_issued = ?,"
        " voids_completed = ? WHERE id = ?",
        (void_charges + pack_charges, int(counts["packs"]), int(counts["voids"]), programme_id),
    )
