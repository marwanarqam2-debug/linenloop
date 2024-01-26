"""Spa and pool towel programmes: pools, points, and par.

A programme is a standing arrangement at one site -- the pool deck,
the spa, the gym -- with a pool of towels per item and exchange
points where guests swap soiled for clean. The pool balance is a
conservation law: every allocated piece is clean, in use, soiled
awaiting collection, in the laundry, lost, or damaged, and the
columns say which. Programme state gates the work: exchanges only
run while active, and ending a programme needs its pieces home.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.hospitality_common import (
    audit_create,
    move_status,
    require_active_item,
    require_bps,
    require_count,
    require_customer_site_plant,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select

PROGRAMME_KINDS = ("spa", "pool", "gym", "beach", "sauna", "other")
PROGRAMME_STATUSES = ("draft", "active", "paused", "ended")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "ended"),
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}

_SELECT = (
    "SELECT tp.*, c.code AS customer_code, s.code AS site_code,"
    " p.code AS plant_code FROM towel_programmes tp"
    " JOIN customers c ON c.id = tp.customer_id"
    " JOIN customer_sites s ON s.id = tp.site_id"
    " JOIN plants p ON p.id = tp.plant_id"
)
_POINT_SELECT = (
    "SELECT ep.*, tp.code AS programme_code FROM towel_exchange_points ep"
    " JOIN towel_programmes tp ON tp.id = ep.programme_id"
)


@mutation
def create_programme(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    plant_code: str,
    name: str,
    kind: str,
    max_loss_bps: int,
    expected_daily_issues: int,
    exchange_cadence_days: int,
    starts_on: str,
    ends_on: str | None = None,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "towel_programmes", code, "towel programme")
    customer, site, plant = require_customer_site_plant(db, customer_code, site_code, plant_code)
    starts = v.parse_date(starts_on, "starts on")
    ends = v.parse_date(ends_on, "ends on") if ends_on else None
    if ends is not None and ends < starts:
        raise ValidationError("ends on must not be before starts on")
    cursor = db.execute(
        "INSERT INTO towel_programmes (code, customer_id, site_id, plant_id, name, kind,"
        " max_loss_bps, expected_daily_issues, exchange_cadence_days, starts_on,"
        " ends_on, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site["id"],
            plant["id"],
            v.require_text(name, "name"),
            v.require_choice(kind, PROGRAMME_KINDS, "kind"),
            require_bps(max_loss_bps, "maximum loss bps"),
            require_count(expected_daily_issues, "expected daily issues", 0, 1000000),
            require_count(exchange_cadence_days, "exchange cadence days", 1, 31),
            starts.isoformat(),
            ends.isoformat() if ends else None,
            actor,
            utc_now(),
        ),
    )
    audit_create(db, actor, "towel_programme", int(cursor.lastrowid or 0), {"code": code})
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE tp.code = ?", code, "towel programme")
    row["pool"] = pool_items(db, int(row["id"]))
    row["points"] = db.query(
        _POINT_SELECT + " WHERE ep.programme_id = ? ORDER BY ep.code", (row["id"],)
    )
    return row


def pool_items(db: Database, programme_id: int) -> list[Row]:
    return db.query(
        "SELECT pi.*, i.code AS item_code, i.name AS item_name, i.weight_grams,"
        " i.replacement_cents FROM towel_pool_items pi"
        " JOIN items i ON i.id = pi.item_id WHERE pi.programme_id = ? ORDER BY i.code",
        (programme_id,),
    )


def list_programmes(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PROGRAMME_STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, PROGRAMME_KINDS, "kind")
    return list_select(
        db,
        _SELECT,
        "tp.code",
        limit,
        ("c.code", customer_code),
        ("tp.status", status),
        ("tp.kind", kind),
    )


@mutation
def set_pool_item(
    db: Database,
    actor: str,
    programme_code: str,
    item_code: str,
    allocated_qty: int,
    min_clean: int,
) -> Row:
    """Allocate (or resize) one item's pool; growth arrives clean.

    Shrinking takes pieces from the clean shelf only -- pieces in
    guests' hands cannot be de-allocated by editing a number.
    """
    programme = get_programme(db, programme_code)
    if programme["status"] == "ended":
        raise StateError(f"programme {programme_code} has ended")
    item = require_active_item(db, item_code)
    require_count(allocated_qty, "allocated quantity", 1, 1000000)
    require_count(min_clean, "minimum clean", 0, allocated_qty)
    existing = db.query_one(
        "SELECT * FROM towel_pool_items WHERE programme_id = ? AND item_id = ?",
        (programme["id"], item["id"]),
    )
    if existing is None:
        db.execute(
            "INSERT INTO towel_pool_items (programme_id, item_id, allocated_qty,"
            " min_clean, clean_on_hand) VALUES (?, ?, ?, ?, ?)",
            (programme["id"], item["id"], allocated_qty, min_clean, allocated_qty),
        )
    else:
        delta = allocated_qty - int(existing["allocated_qty"])
        if delta < 0 and -delta > int(existing["clean_on_hand"]):
            raise ValidationError(
                f"shrinking {item_code} by {-delta} exceeds the"
                f" {existing['clean_on_hand']} clean on hand"
            )
        db.execute(
            "UPDATE towel_pool_items SET allocated_qty = ?, min_clean = ?,"
            " clean_on_hand = clean_on_hand + ? WHERE id = ?",
            (allocated_qty, min_clean, delta, existing["id"]),
        )
    db.audit(
        actor,
        "towel_programme.pool",
        "towel_programme",
        int(programme["id"]),
        {"code": programme_code, "item": item_code, "allocated": allocated_qty},
    )
    return get_programme(db, programme_code)


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, PROGRAMME_STATUSES, "status")
    programme = get_programme(db, code)
    if status == "active" and programme["status"] == "draft" and not programme["pool"]:
        raise StateError(f"programme {code} has no pool items; allocate before activating")
    if status == "ended":
        out = sum(
            int(row["in_use"]) + int(row["soiled_awaiting"]) + int(row["in_laundry"])
            for row in programme["pool"]
        )
        if out > 0:
            raise StateError(
                f"programme {code} still has {out} piece(s) out; bring them home first"
            )
    move_status(
        db, actor, "towel_programmes", "towel_programme", programme, code, status, _TRANSITIONS
    )
    return get_programme(db, code)


def pool_row(db: Database, programme_id: int, item_code: str) -> Row:
    row = db.query_one(
        "SELECT pi.*, i.code AS item_code, i.replacement_cents, i.weight_grams"
        " FROM towel_pool_items pi JOIN items i ON i.id = pi.item_id"
        " WHERE pi.programme_id = ? AND i.code = ?",
        (programme_id, v.require_code(item_code, "item code")),
    )
    if row is None:
        raise ConflictError(f"item {item_code} is not in this programme's pool")
    return row
