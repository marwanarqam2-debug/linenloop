"""Stock quarantine: pooled linen held out of circulation.

Quarantining moves quantity out of a pooled balance into a named
record valued at replacement cents, with a ledger movement.
Disposition releases, destroys or reprocesses it exactly once."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.healthcare_common import (
    checked_moment,
    insert_row,
    require_count,
    resolve_hospital,
    set_pack_status,
    update_row,
)
from linenloop.inventory import apply_pool_delta, record_movement
from linenloop.items import get_item
from linenloop.outbreaks import get_outbreak
from linenloop.records import ensure_new_code, fetch_by_code, list_select

QUARANTINE_STATUSES = ("quarantined", "released", "destroyed", "reprocessed")
SOURCE_LOCATIONS = ("customer", "plant")
DISPOSITIONS = ("released", "destroyed", "reprocessed")
_SELECT = (
    "SELECT q.*, i.code AS item_code, cu.code AS customer_code,"
    " s.code AS site_code, o.code AS outbreak_code"
    " FROM stock_quarantines q JOIN items i ON i.id = q.item_id"
    " JOIN customers cu ON cu.id = q.customer_id"
    " LEFT JOIN customer_sites s ON s.id = q.site_id"
    " LEFT JOIN outbreaks o ON o.id = q.outbreak_id"
)


@mutation
def quarantine_stock(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    customer_code: str,
    quantity: int,
    source_location: str,
    reason: str,
    at: str,
    site_code: str | None = None,
    outbreak_code: str | None = None,
) -> Row:
    """Hold pooled stock out of circulation under a named record."""
    code = v.require_code(code, "quarantine code")
    source = v.require_choice(source_location, SOURCE_LOCATIONS, "source location")
    quantity = require_count(quantity, "quantity", 1, 1000000)
    item = get_item(db, item_code)
    customer, site = resolve_hospital(db, customer_code, site_code)
    outbreak = None
    if outbreak_code:
        outbreak = get_outbreak(db, outbreak_code)
        if int(outbreak["customer_id"]) != int(customer["id"]):
            raise ConflictError(
                f"outbreak {outbreak_code} belongs to"
                f" {outbreak['customer_code']}, not {customer_code}"
            )
        if outbreak["status"] not in ("declared", "contained"):
            raise StateError(f"outbreak {outbreak_code} is {outbreak['status']}")
    ensure_new_code(db, "stock_quarantines", code, "stock quarantine")
    # The pool write refuses an overdraw inside this transaction, so
    # a quarantine can never hold stock that was not there.
    apply_pool_delta(
        db,
        int(item["id"]),
        source,
        -quantity,
        customer_id=int(customer["id"]) if source == "customer" else None,
    )
    record_movement(
        db,
        actor,
        int(item["id"]),
        source,
        "quarantine",
        quantity,
        f"quarantine {code}",
        customer_id=int(customer["id"]) if source == "customer" else None,
    )
    unit_value = int(item["replacement_cents"])
    quarantine_id = insert_row(
        db,
        "stock_quarantines",
        {
            "code": code,
            "item_id": int(item["id"]),
            "customer_id": int(customer["id"]),
            "site_id": int(site["id"]) if site else None,
            "outbreak_id": int(outbreak["id"]) if outbreak else None,
            "source_location": source,
            "quantity": quantity,
            "unit_value_cents": unit_value,
            "total_value_cents": unit_value * quantity,
            "reason": v.require_text(reason, "reason", 500),
            "quarantined_by": actor,
            "quarantined_at": checked_moment(at, "at"),
            "created_at": utc_now(),
        },
    )
    db.audit(
        actor,
        "quarantine.create",
        "stock_quarantine",
        quarantine_id,
        {"code": code, "item": item_code, "quantity": quantity},
    )
    return get_quarantine(db, code)


def get_quarantine(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE q.code = ?", code, "stock quarantine", "quarantine code"
    )


def list_quarantines(
    db: Database,
    status: str | None = None,
    customer_code: str | None = None,
    outbreak_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, QUARANTINE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "q.quarantined_at DESC, q.code",
        limit,
        ("q.status", status),
        ("cu.code", customer_code),
        ("o.code", outbreak_code),
    )


@mutation
def decide_quarantine(
    db: Database,
    actor: str,
    code: str,
    disposition: str,
    at: str,
    note: str = "",
) -> Row:
    """Release, destroy or reprocess quarantined stock exactly once."""
    disposition = v.require_choice(disposition, DISPOSITIONS, "disposition")
    quarantine = get_quarantine(db, code)
    if quarantine["status"] != "quarantined":
        raise StateError(f"quarantine {code} is already {quarantine['status']}")
    if quarantine["outbreak_id"]:
        outbreak = get_outbreak(db, str(quarantine["outbreak_code"]))
        if outbreak["severity"] in ("high", "critical") and (actor == quarantine["quarantined_by"]):
            raise ConflictError(
                f"stock quarantined under a {outbreak['severity']} outbreak"
                " cannot be decided by the person who quarantined it"
            )
    quantity = int(quarantine["quantity"])
    item_id = int(quarantine["item_id"])
    customer_id = int(quarantine["customer_id"])
    target = {
        "released": str(quarantine["source_location"]),
        "destroyed": "retired",
        "reprocessed": "wash",
    }[disposition]
    apply_pool_delta(
        db,
        item_id,
        target,
        quantity,
        customer_id=customer_id if target == "customer" else None,
    )
    record_movement(
        db,
        actor,
        item_id,
        "quarantine",
        target,
        quantity,
        f"quarantine {code} {disposition}",
        customer_id=customer_id if target == "customer" else None,
    )
    update_row(
        db,
        "stock_quarantines",
        int(quarantine["id"]),
        {
            "status": disposition,
            "disposition": disposition,
            "decided_by": actor,
            "decided_at": checked_moment(at, "at"),
            "decision_note": v.optional_text(note, "note", 500),
        },
    )
    db.audit(
        actor,
        "quarantine.decide",
        "stock_quarantine",
        int(quarantine["id"]),
        {"code": code, "disposition": disposition},
    )
    return get_quarantine(db, code)


@mutation
def quarantine_outbreak_packs(
    db: Database, actor: str, outbreak_code: str, at: str
) -> dict[str, object]:
    """Quarantine every sterile/issued pack held at the outbreak scope."""
    outbreak = get_outbreak(db, outbreak_code)
    if outbreak["status"] not in ("declared", "contained"):
        raise StateError(f"outbreak {outbreak_code} is {outbreak['status']}")
    packs = db.query(
        "SELECT * FROM sterile_packs WHERE holder_customer_id = ?"
        " AND (? IS NULL OR holder_site_id = ?)"
        " AND status IN ('sterile', 'issued', 'reserved') ORDER BY code",
        (outbreak["customer_id"], outbreak["site_id"], outbreak["site_id"]),
    )
    if not packs:
        raise ConflictError(f"no packs are held at the scope of outbreak {outbreak_code}")
    for pack in packs:
        set_pack_status(
            db,
            actor,
            pack,
            "outbreak_quarantine",
            "quarantined",
            at,
            extra={"quarantine_reason": f"outbreak {outbreak_code}"},
            reference=outbreak_code,
        )
    db.audit(
        actor,
        "outbreak.quarantine_packs",
        "outbreak",
        int(outbreak["id"]),
        {"code": outbreak_code, "packs": len(packs)},
    )
    return {
        "outbreak_code": outbreak_code,
        "quarantined": len(packs),
        "pack_codes": [str(pack["code"]) for pack in packs],
    }


def quarantine_summary(db: Database, customer_code: str | None = None) -> Row:
    row = db.query_one(
        "SELECT COUNT(*) AS records,"
        " COALESCE(SUM(quantity), 0) AS quantity,"
        " COALESCE(SUM(total_value_cents), 0) AS value_cents"
        " FROM stock_quarantines q JOIN customers cu ON cu.id = q.customer_id"
        " WHERE q.status = 'quarantined' AND (? IS NULL OR cu.code = ?)",
        (customer_code, customer_code),
    )
    return {
        "customer_code": customer_code or "-",
        "open_records": int(row["records"]) if row else 0,
        "quarantined_quantity": int(row["quantity"]) if row else 0,
        "quarantined_value_cents": int(row["value_cents"]) if row else 0,
    }
