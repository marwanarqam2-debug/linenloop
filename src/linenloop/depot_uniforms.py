"""Driver and warehouse uniform programmes and per-wearer issues.

A programme is one role's uniform at one depot: how many sets each
person holds, how often they cycle through the wash, and -- derived
from its garment lines, never typed in -- what a set costs per week
and what replacing a set costs. Lines are added while the programme
is a draft; activation freezes the economics an issue will snapshot.
Issues against a programme live in :mod:`linenloop.depot_issues`;
retiring a programme refuses while any issue is still open.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_common import (
    ROLE_KINDS,
    garment_code,
    insert_child_row,
    require_cents,
    require_count,
    stamp,
)
from linenloop.depot_sites import require_active_depot
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

PROGRAMME_STATUSES = ("draft", "active", "suspended", "retired")
_PROGRAMME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
_PROGRAMME_SELECT = (
    "SELECT x.*, d.code AS depot_code FROM depot_uniform_programmes x"
    " JOIN depot_sites d ON d.id = x.depot_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    depot_code: str,
    role_kind: str,
    name: str,
    sets_per_person: int,
    wash_cycle_days: int,
) -> Row:
    depot = require_active_depot(db, depot_code)
    create_coded(
        db,
        actor,
        "depot_uniform_programmes",
        "depot_uniform_programme",
        "uniform programme",
        {
            "code": v.require_code(code, "uniform programme code"),
            "depot_id": int(depot["id"]),
            "role_kind": v.require_choice(role_kind, ROLE_KINDS, "role kind"),
            "name": v.require_text(name, "programme name"),
            "sets_per_person": require_count(sets_per_person, "sets per person", 1, 14),
            "wash_cycle_days": require_count(wash_cycle_days, "wash cycle days", 1, 31),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def programme_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PROGRAMME_SELECT, code, "uniform programme")


def get_programme(db: Database, code: str) -> Row:
    programme = programme_row(db, code)
    programme["lines"] = list_child_rows(
        db, "depot_uniform_lines", "programme_id", int(programme["id"]), 500
    )
    return programme


def list_programmes(
    db: Database, depot_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    return list_select(
        db,
        _PROGRAMME_SELECT,
        "d.code, x.role_kind, x.code",
        limit,
        ("d.code", depot_code or None),
        ("x.status", cleaned),
    )


@mutation
def add_line(
    db: Database,
    actor: str,
    programme_code: str,
    garment: str,
    garment_name: str,
    qty_per_set: int,
    weekly_unit_charge_cents: int = 0,
    replacement_unit_cents: int = 0,
) -> Row:
    garment = garment_code(garment)
    qty = require_count(qty_per_set, "quantity per set", 1, 20)
    weekly = require_cents(weekly_unit_charge_cents, "weekly unit charge cents")
    replacement = require_cents(replacement_unit_cents, "replacement unit cents")
    programme = programme_row(db, programme_code)
    if programme["status"] != "draft":
        raise StateError(
            f"uniform programme {programme_code} is {programme['status']};"
            " garment lines need a draft programme"
        )
    if db.query_one(
        "SELECT id FROM depot_uniform_lines WHERE programme_id = ? AND garment_code = ?",
        (programme["id"], garment),
    ):
        raise ConflictError(f"uniform programme {programme_code} already carries garment {garment}")
    insert_child_row(
        db,
        "depot_uniform_lines",
        {
            "programme_id": int(programme["id"]),
            "garment_code": garment,
            "garment_name": v.require_text(garment_name, "garment name"),
            "qty_per_set": qty,
            "weekly_unit_charge_cents": weekly,
            "replacement_unit_cents": replacement,
        },
    )
    db.execute(
        "UPDATE depot_uniform_programmes SET garments_per_set = garments_per_set + ?,"
        " weekly_set_charge_cents = weekly_set_charge_cents + ?,"
        " replacement_set_cents = replacement_set_cents + ? WHERE id = ?",
        (qty, qty * weekly, qty * replacement, programme["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_uniform_programme.line_add",
        "depot_uniform_programme",
        int(programme["id"]),
        {"code": programme_code, "garment_code": garment, "qty_per_set": qty},
    )
    return get_programme(db, programme_code)


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = programme_row(db, code)
    target = status.strip().lower()
    if target == "active" and int(programme["garments_per_set"]) == 0:
        raise StateError(
            f"uniform programme {code} has no garment lines; there is nothing to issue"
        )
    if target == "retired":
        open_issues = db.query_one(
            "SELECT COUNT(*) AS n FROM depot_uniform_issues"
            " WHERE programme_id = ? AND status IN ('issued', 'part_returned')",
            (programme["id"],),
        )
        if open_issues and int(open_issues["n"]):
            raise ConflictError(
                f"uniform programme {code} still has {open_issues['n']} open"
                " issue(s); account for those sets before retiring it"
            )
    move_status(
        db,
        actor,
        "depot_uniform_programmes",
        "depot_uniform_programme",
        "uniform programme",
        programme,
        status,
        _PROGRAMME_TRANSITIONS,
    )
    return get_programme(db, code)
