"""Voids and tenancy packs under a housing programme.

A void moves ``notified -> in_progress -> ready -> relet`` and
charges the programme's snapshot void unit price on ready, with
its turnaround in days derived from the explicit dates; one live
void per property per programme. A tenancy pack is issued to a
tenancy reference -- never a person's name -- at the snapshot pack
unit price, and closes by return, with a basis-point refund share
of its charge, or by second-person write-off. Both records feed
the programme totals recomputed in
:mod:`linenloop.civic_housing`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    bps_share,
    property_code,
    reference_code,
    require_bps,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.civic_housing import recompute_programme, require_active_programme
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, move_status

VOID_STATUSES = ("notified", "in_progress", "ready", "relet", "cancelled")
_VOID_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "notified": ("in_progress", "cancelled"),
    "in_progress": ("ready", "cancelled"),
    "ready": ("relet",),
    "relet": (),
    "cancelled": (),
}
VOID_MOVE_KINDS = ("start", "ready", "relet", "cancel")
PACK_STATUSES = ("issued", "returned", "written_off")
PACK_MOVE_KINDS = ("return", "write_off")

_VOID_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM civic_voids x"
    " JOIN civic_housing_programmes p ON p.id = x.programme_id"
)
_PACK_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM civic_tenancy_packs x"
    " JOIN civic_housing_programmes p ON p.id = x.programme_id"
)


@mutation
def add_void(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    property_ref: str,
    void_on: str,
) -> Row:
    code = v.require_code(code, "void code")
    prop = property_code(property_ref)
    day = v.parse_date(void_on, "void date")
    programme = require_active_programme(db, programme_code)
    if not str(programme["starts_on"]) <= day.isoformat() <= str(programme["ends_on"]):
        raise ValidationError(
            f"void dated {day} sits outside programme {programme_code}"
            f" {programme['starts_on']}..{programme['ends_on']}"
        )
    live = db.query_one(
        "SELECT code FROM civic_voids WHERE programme_id = ? AND property_code = ?"
        " AND status IN ('notified', 'in_progress', 'ready')",
        (programme["id"], prop),
    )
    if live:
        raise ConflictError(
            f"property {prop} already has live void {live['code']} under programme {programme_code}"
        )
    create_coded(
        db,
        actor,
        "civic_voids",
        "civic_void",
        "void",
        {
            "code": code,
            "programme_id": int(programme["id"]),
            "property_code": prop,
            "void_on": day.isoformat(),
            "charge_cents": int(programme["void_unit_cents"]),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return fetch_coded_row(db, _VOID_SELECT, code, "void")


@mutation
def move_void(db: Database, actor: str, code: str, kind: str, on: str) -> Row:
    """Start, ready, relet or cancel one void, dates explicit."""
    move = v.require_choice(kind, VOID_MOVE_KINDS, "void move kind")
    day = v.parse_date(on, "move date")
    void = fetch_coded_row(db, _VOID_SELECT, code, "void")
    if day.isoformat() < str(void["void_on"]):
        raise ValidationError(f"void {code} cannot move on {day}, before it fell void")
    target = {"start": "in_progress", "ready": "ready", "relet": "relet", "cancel": "cancelled"}[
        move
    ]
    extra: dict[str, object] = {}
    if move == "start":
        extra = {"started_on": day.isoformat()}
    elif move == "ready":
        if void["started_on"] and day.isoformat() < str(void["started_on"]):
            raise ValidationError(f"void {code} cannot be ready before it was started")
        extra = {
            "ready_on": day.isoformat(),
            "turnaround_days": (day - v.parse_date(str(void["void_on"]))).days,
        }
    elif move == "relet":
        if day.isoformat() < str(void["ready_on"]):
            raise ValidationError(f"void {code} cannot relet before it was ready")
        extra = {"relet_on": day.isoformat()}
    move_status(
        db,
        actor,
        "civic_voids",
        "civic_void",
        "void",
        void,
        target,
        _VOID_TRANSITIONS,
        extra=extra,
    )
    recompute_programme(db, int(void["programme_id"]))
    return fetch_coded_row(db, _VOID_SELECT, code, "void")


@mutation
def issue_pack(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    property_ref: str,
    tenancy_code: str,
    issued_on: str,
    items_count: int,
) -> Row:
    code = v.require_code(code, "tenancy pack code")
    prop = property_code(property_ref)
    tenancy = reference_code(tenancy_code, "tenancy code")
    day = v.parse_date(issued_on, "issued date")
    items = require_count(items_count, "items count", 1)
    programme = require_active_programme(db, programme_code)
    if not str(programme["starts_on"]) <= day.isoformat() <= str(programme["ends_on"]):
        raise ValidationError(
            f"pack issued {day} sits outside programme {programme_code}"
            f" {programme['starts_on']}..{programme['ends_on']}"
        )
    live = db.query_one(
        "SELECT code FROM civic_tenancy_packs WHERE programme_id = ?"
        " AND tenancy_code = ? AND status = 'issued'",
        (programme["id"], tenancy),
    )
    if live:
        raise ConflictError(
            f"tenancy {tenancy} already holds issued pack {live['code']}"
            f" under programme {programme_code}"
        )
    create_coded(
        db,
        actor,
        "civic_tenancy_packs",
        "civic_tenancy_pack",
        "tenancy pack",
        {
            "code": code,
            "programme_id": int(programme["id"]),
            "property_code": prop,
            "tenancy_code": tenancy,
            "issued_on": day.isoformat(),
            "items_count": items,
            "charge_cents": int(programme["pack_unit_cents"]),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    recompute_programme(db, int(programme["id"]))
    return fetch_coded_row(db, _PACK_SELECT, code, "tenancy pack")


@mutation
def move_pack(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    on: str,
    refund_bps: int = 0,
) -> Row:
    """Return a pack with a refund share, or write it off (second person)."""
    move = v.require_choice(kind, PACK_MOVE_KINDS, "pack move kind")
    day = v.parse_date(on, "move date")
    refund_share = require_bps(refund_bps, "refund bps")
    pack = fetch_coded_row(db, _PACK_SELECT, code, "tenancy pack")
    if pack["status"] != "issued":
        raise StateError(f"tenancy pack {code} is {pack['status']}; it is already closed")
    if day.isoformat() < str(pack["issued_on"]):
        raise ValidationError(f"pack {code} cannot close on {day}, before it was issued")
    if move == "write_off":
        require_second_person(actor, str(pack["created_by"]), f"pack {code} write-off")
        if refund_share:
            raise ValidationError("a written-off pack refunds nothing; refund bps must be 0")
        status, refund = "written_off", 0
    else:
        status = "returned"
        refund = bps_share(int(pack["charge_cents"]), refund_share)
    db.execute(
        "UPDATE civic_tenancy_packs SET status = ?, refund_cents = ?,"
        " closed_on = ?, closed_by = ? WHERE id = ?",
        (status, refund, day.isoformat(), actor, pack["id"]),
    )
    audit_row(
        db,
        actor,
        f"civic_tenancy_pack.{move}",
        "civic_tenancy_pack",
        int(pack["id"]),
        {"code": code, "refund_cents": refund, "on": day.isoformat()},
    )
    recompute_programme(db, int(pack["programme_id"]))
    return fetch_coded_row(db, _PACK_SELECT, code, "tenancy pack")
