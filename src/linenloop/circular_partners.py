"""Recycling partners: process, fibres, capacity, certification.

A partner is one destination the circular desk may promise sorted
textile to: a reuse sorter, a mechanical or chemical recycler, a
downcycler, or a disposal site. The row carries the process kind,
a certification with expiry, and a capacity in grams for one
explicit period. Accepted fibres are child rows with maximum
share caps, because stretch fibre is what breaks mechanical
lines. Activation demands an accepted fibre and a certification
in force; suspension blocks new shipments; retirement refuses
while loads are promised; capacity renews into a fresh period.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import (
    CHILD_TABLES,
    fibre,
    party_code,
    process,
    require_bps,
    require_date_order,
    require_grams,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    insert_child,
    list_select,
    move_status,
    row_by_id,
    stamp,
)

PARTNER_STATUSES = ("draft", "active", "suspended", "retired")
_PARTNER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": ("draft",),
}
_PARTNER_SELECT = "SELECT x.* FROM circular_partners x"
# Shipments in these states hold capacity and stream grams;
# cancelled and rejected loads release both.
COMMITTED_STATUSES = ("planned", "dispatched", "received")


@mutation
def add_partner(
    db: Database,
    actor: str,
    code: str,
    name: str,
    process_kind: str,
    country_code: str,
    capacity_grams: int,
    capacity_start_on: str,
    capacity_end_on: str,
    certification_ref: str,
    certified_until_on: str,
) -> Row:
    code = v.require_code(code, "partner code")
    start = v.parse_date(capacity_start_on, "capacity start")
    end = v.parse_date(capacity_end_on, "capacity end")
    require_date_order(start, end, "capacity start", "capacity end")
    certified_until = v.parse_date(certified_until_on, "certified until")
    create_coded(
        db,
        actor,
        "circular_partners",
        "circular_partner",
        "recycling partner",
        {
            "code": code,
            "name": v.require_text(name, "partner name"),
            "process_kind": process(process_kind),
            "country_code": party_code(country_code, "country code"),
            "capacity_grams": require_grams(capacity_grams, "capacity grams", 1),
            "capacity_start_on": start.isoformat(),
            "capacity_end_on": end.isoformat(),
            "certification_ref": v.require_text(certification_ref, "certification reference"),
            "certified_until_on": certified_until.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "process_kind": process(process_kind)},
    )
    return get_partner(db, code)


def get_partner(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PARTNER_SELECT, code, "recycling partner")


def list_partners(
    db: Database,
    status: str | None = None,
    process_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PARTNER_STATUSES)
    kind = process(process_kind) if process_kind else None
    return list_select(
        db,
        _PARTNER_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.process_kind", kind),
    )


def partner_fibres(db: Database, partner_id: int) -> list[Row]:
    """Accepted fibres with share caps, in fibre order."""
    return db.query(
        "SELECT fibre_kind, max_share_bps FROM circular_partner_fibres"
        " WHERE partner_id = ? ORDER BY fibre_kind",
        (partner_id,),
    )


def committed_grams(db: Database, partner: Row) -> int:
    """Grams promised inside the partner's current capacity window."""
    marks = ", ".join("?" for _ in COMMITTED_STATUSES)
    row = db.query_one(
        "SELECT COALESCE(SUM(grams), 0) AS total FROM circular_shipments"  # noqa: S608
        f" WHERE partner_id = ? AND status IN ({marks})"
        " AND planned_on BETWEEN ? AND ?",
        (
            partner["id"],
            *COMMITTED_STATUSES,
            partner["capacity_start_on"],
            partner["capacity_end_on"],
        ),
    )
    return int(row["total"]) if row else 0


def partner_detail(db: Database, code: str) -> Row:
    """One partner with accepted fibres and capacity utilisation."""
    partner = get_partner(db, code)
    committed = committed_grams(db, partner)
    partner["fibres"] = partner_fibres(db, int(partner["id"]))
    partner["committed_grams"] = committed
    partner["remaining_grams"] = int(partner["capacity_grams"]) - committed
    partner["utilisation_bps"] = ratio_bps(committed, int(partner["capacity_grams"]))
    return partner


@mutation
def add_partner_fibre(
    db: Database,
    actor: str,
    partner_code: str,
    fibre_kind: str,
    max_share_bps: int = 10000,
) -> Row:
    """Accept one fibre, optionally capped as a share of a lot."""
    partner = get_partner(db, partner_code)
    if partner["status"] == "retired":
        raise StateError(f"partner {partner_code} is retired; reinstate it before editing fibres")
    kind = fibre(fibre_kind)
    cap = v.require_int(require_bps(max_share_bps, "max share bps"), "max share bps", 1, 10000)
    existing = db.query_one(
        "SELECT id FROM circular_partner_fibres WHERE partner_id = ? AND fibre_kind = ?",
        (partner["id"], kind),
    )
    if existing:
        raise ConflictError(f"partner {partner_code} already accepts {kind}")
    row_id = insert_child(
        db,
        "circular_partner_fibres",
        {"partner_id": partner["id"], "fibre_kind": kind, "max_share_bps": cap},
        CHILD_TABLES,
    )
    audit_row(
        db,
        actor,
        "circular_partner.fibre",
        "circular_partner",
        int(partner["id"]),
        {"code": partner_code, "fibre_kind": kind, "max_share_bps": cap},
    )
    row = row_by_id(db, "circular_partner_fibres", row_id)
    row["partner_code"] = partner_code
    return row


@mutation
def set_partner_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Activate, suspend, retire or reinstate a partner.

    Activation is dated and demands an accepted fibre plus a
    certification in force; retirement refuses while loads are
    promised or moving; reinstatement lands in draft.
    """
    partner = get_partner(db, code)
    target = v.require_choice(status, PARTNER_STATUSES, "status")
    if target == "active":
        if not on:
            raise StateError(f"activating partner {code} needs an explicit date")
        day = v.parse_date(on, "activation date")
        if not partner_fibres(db, int(partner["id"])):
            raise StateError(f"partner {code} accepts no fibres yet; add one before activating")
        if str(partner["certified_until_on"]) < day.isoformat():
            raise StateError(
                f"partner {code} certification expired on"
                f" {partner['certified_until_on']}; it cannot activate on {day}"
            )
    if target == "retired":
        marks = ", ".join("?" for _ in ("planned", "dispatched"))
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM circular_shipments"  # noqa: S608
            f" WHERE partner_id = ? AND status IN ({marks})",
            (partner["id"], "planned", "dispatched"),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"partner {code} still has {live['n']} planned or dispatched"
                " shipment(s); finish or abandon those first"
            )
    move_status(
        db,
        actor,
        "circular_partners",
        "circular_partner",
        "recycling partner",
        partner,
        target,
        _PARTNER_TRANSITIONS,
    )
    return partner_detail(db, code)


@mutation
def renew_capacity(
    db: Database,
    actor: str,
    code: str,
    capacity_grams: int,
    capacity_start_on: str,
    capacity_end_on: str,
) -> Row:
    """Open a fresh capacity period after the current one ends.

    Periods never overlap, so committed grams are always
    measured against exactly one window.
    """
    partner = get_partner(db, code)
    if partner["status"] == "retired":
        raise StateError(f"partner {code} is retired; reinstate it before renewing capacity")
    start = v.parse_date(capacity_start_on, "capacity start")
    end = v.parse_date(capacity_end_on, "capacity end")
    require_date_order(start, end, "capacity start", "capacity end")
    if start.isoformat() <= str(partner["capacity_end_on"]):
        raise ConflictError(
            f"new capacity period for {code} must start after"
            f" {partner['capacity_end_on']}, the current period end"
        )
    grams = require_grams(capacity_grams, "capacity grams", 1)
    db.execute(
        "UPDATE circular_partners SET capacity_grams = ?,"
        " capacity_start_on = ?, capacity_end_on = ? WHERE id = ?",
        (grams, start.isoformat(), end.isoformat(), partner["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_partner.capacity",
        "circular_partner",
        int(partner["id"]),
        {
            "code": code,
            "capacity_grams": grams,
            "capacity_start_on": start.isoformat(),
            "capacity_end_on": end.isoformat(),
        },
    )
    return partner_detail(db, code)
