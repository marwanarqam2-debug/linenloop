"""Sterile packs: individually tracked packs through their lifecycle.

Assembled from an active pack type, sterilised in a cycle, issued
to a hospital site, opened or returned unopened. Expiry is a date:
issuing or opening after it is refused. Every move appends a pack
event. Issuing into an outbreak site needs its enhanced protocol."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.healthcare_common import (
    checked_moment,
    date_of,
    insert_row,
    open_outbreak_for,
    record_pack_event,
    resolve_hospital,
    set_pack_status,
)
from linenloop.laundry import get_batch
from linenloop.pack_types import get_pack_type
from linenloop.records import ensure_new_code, fetch_by_code, list_select

PACK_STATUSES = (
    "assembled",
    "sterilising",
    "sterile",
    "reserved",
    "issued",
    "opened",
    "returned_soiled",
    "quarantined",
    "recalled",
    "expired",
    "retired",
)
PACK_SELECT = (
    "SELECT p.*, t.code AS pack_type_code, t.name AS pack_type_name,"
    " t.method, t.shelf_life_days, t.price_cents,"
    " cu.code AS holder_customer_code, s.code AS holder_site_code,"
    " b.code AS wash_batch_code, cy.code AS last_cycle_code"
    " FROM sterile_packs p"
    " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
    " LEFT JOIN customers cu ON cu.id = p.holder_customer_id"
    " LEFT JOIN customer_sites s ON s.id = p.holder_site_id"
    " LEFT JOIN wash_batches b ON b.id = p.wash_batch_id"
    " LEFT JOIN sterilisation_cycles cy ON cy.id = p.last_cycle_id"
)


def get_pack(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{PACK_SELECT} WHERE p.code = ?", code, "sterile pack", "pack code")


def list_packs(
    db: Database,
    status: str | None = None,
    pack_type_code: str | None = None,
    customer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PACK_STATUSES)
    return list_select(
        db,
        PACK_SELECT,
        "p.expires_on, p.code",
        limit,
        ("p.status", status),
        ("t.code", pack_type_code),
        ("cu.code", customer_code),
    )


def list_pack_events(db: Database, pack_code: str, limit: int = 500) -> list[Row]:
    pack = get_pack(db, pack_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT * FROM pack_events WHERE pack_id = ? ORDER BY id LIMIT ?",
        (pack["id"], limit),
    )


@mutation
def assemble_pack(
    db: Database,
    actor: str,
    code: str,
    pack_type_code: str,
    assembled_on: str,
    wash_batch_code: str | None = None,
) -> Row:
    """Assemble one pack, optionally from a finished thermal batch."""
    code = v.require_code(code, "pack code")
    pack_type = get_pack_type(db, pack_type_code)
    if pack_type["status"] != "active":
        raise StateError(f"pack type {pack_type_code} is {pack_type['status']}")
    batch_id = None
    if wash_batch_code:
        batch = get_batch(db, wash_batch_code)
        if batch["status"] != "done":
            raise StateError(f"wash batch {wash_batch_code} is {batch['status']}")
        if batch["program"] != "thermal_disinfect":
            raise ConflictError(
                f"wash batch {wash_batch_code} ran {batch['program']};"
                " sterile pack contents need thermal_disinfect"
            )
        batch_id = int(batch["id"])
    ensure_new_code(db, "sterile_packs", code, "sterile pack")
    pack_id = insert_row(
        db,
        "sterile_packs",
        {
            "code": code,
            "pack_type_id": int(pack_type["id"]),
            "assembled_on": v.parse_date(assembled_on, "assembled on").isoformat(),
            "wash_batch_id": batch_id,
            "created_by": actor,
            "created_at": utc_now(),
        },
    )
    pack = get_pack(db, code)
    record_pack_event(
        db,
        actor,
        {**pack, "status": ""},
        "assemble",
        "assembled",
        f"{pack['assembled_on']}T00:00",
        reference=wash_batch_code or "",
    )
    db.audit(
        actor, "pack.assemble", "sterile_pack", pack_id, {"code": code, "pack_type": pack_type_code}
    )
    return pack


def _require_sterile_usable(pack: Row, at: str, verb: str) -> None:
    if pack["status"] != "sterile":
        raise StateError(f"pack {pack['code']} is {pack['status']}, not sterile")
    if not pack["expires_on"] or date_of(at, "at") > v.parse_date(
        str(pack["expires_on"]), "expires on"
    ):
        raise StateError(
            f"pack {pack['code']} expired on {pack['expires_on']}; it cannot be {verb}"
        )


@mutation
def issue_pack(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    issued_at: str,
    site_code: str | None = None,
    delivery_code: str | None = None,
) -> Row:
    """Issue a sterile, unexpired pack to a hospital site."""
    pack = get_pack(db, code)
    _require_sterile_usable(pack, issued_at, "issued")
    customer, site = resolve_hospital(db, customer_code, site_code)
    if delivery_code:
        delivery = get_delivery(db, delivery_code)
        if delivery["customer_code"] != customer_code:
            raise ConflictError(
                f"delivery {delivery_code} serves {delivery['customer_code']}, not {customer_code}"
            )
        if delivery["status"] not in ("dispatched", "delivered"):
            raise StateError(f"delivery {delivery_code} is {delivery['status']}")
    outbreak = open_outbreak_for(db, int(customer["id"]), int(site["id"]) if site else None)
    if outbreak and not outbreak["enhanced_activated_at"]:
        raise StateError(
            f"outbreak {outbreak['code']} covers {customer_code} and its"
            " enhanced protocol is not active; packs are not issued into it"
        )
    set_pack_status(
        db,
        actor,
        pack,
        "issue",
        "issued",
        issued_at,
        extra={
            "holder_customer_id": int(customer["id"]),
            "holder_site_id": int(site["id"]) if site else None,
            "issued_at": checked_moment(issued_at, "issued at"),
        },
        reference=delivery_code or customer_code,
    )
    db.audit(
        actor,
        "pack.issue",
        "sterile_pack",
        int(pack["id"]),
        {"code": code, "customer": customer_code, "site": site_code},
    )
    return get_pack(db, code)


@mutation
def open_pack(db: Database, actor: str, code: str, opened_at: str) -> Row:
    """Open an issued pack outside a theatre case (ward procedure)."""
    pack = get_pack(db, code)
    if pack["status"] != "issued":
        raise StateError(f"pack {code} is {pack['status']}, not issued")
    if pack["expires_on"] and date_of(opened_at, "opened at") > v.parse_date(
        str(pack["expires_on"]), "expires on"
    ):
        raise StateError(f"pack {code} expired on {pack['expires_on']}")
    set_pack_status(
        db,
        actor,
        pack,
        "open",
        "opened",
        opened_at,
        extra={"opened_at": checked_moment(opened_at, "opened at")},
    )
    db.audit(actor, "pack.open", "sterile_pack", int(pack["id"]), {"code": code})
    return get_pack(db, code)


@mutation
def return_pack(db: Database, actor: str, code: str, returned_at: str, seal_intact: bool) -> Row:
    """Return an issued/opened pack; only a sealed unexpired pack is sterile."""
    if type(seal_intact) is not bool:
        raise ValidationError(f"seal intact must be true or false: {seal_intact!r}")
    pack = get_pack(db, code)
    if pack["status"] not in ("issued", "opened"):
        raise StateError(f"pack {code} is {pack['status']}; nothing to return")
    expired = bool(pack["expires_on"]) and date_of(returned_at, "returned at") > v.parse_date(
        str(pack["expires_on"]), "expires on"
    )
    if pack["status"] == "issued" and seal_intact and not expired:
        target = "sterile"
    elif expired and pack["status"] == "issued":
        target = "expired"
    else:
        target = "returned_soiled"
    set_pack_status(
        db,
        actor,
        pack,
        "return",
        target,
        returned_at,
        extra={
            "holder_customer_id": None,
            "holder_site_id": None,
            "issued_at": None,
        },
        detail="seal intact" if seal_intact else "seal broken",
    )
    db.audit(actor, "pack.return", "sterile_pack", int(pack["id"]), {"code": code, "to": target})
    return get_pack(db, code)
