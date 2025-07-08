"""Capacity auction lots: scarce peak slots, offered once.

A lot is one plant's wash capacity for one slot date and window,
offered at a reserve price per piece. Lots move
``draft -> open -> cleared -> settled``; ``cancelled`` is reachable
from draft or open and rejects every live bid, because a cancelled
slot must not leave bidders believing they hold capacity. Clearing
and settlement live in :mod:`linenloop.market_bids` and
:mod:`linenloop.market_settlement`; this module owns the lot
lifecycle up to the moment bidding opens.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.market_common import (
    create_row,
    fetch_coded,
    list_rows,
    require_cents,
    require_pieces,
    resolve_plant,
    stamp,
)
from linenloop.records import check_transition, record_status_change

LOT_STATUSES = ("draft", "open", "cleared", "settled", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("cancelled",),
    "cleared": (),
    "settled": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, p.code AS plant_code,"
    " (SELECT COUNT(*) FROM market_auction_bids b WHERE b.lot_id = x.id"
    "  AND b.status = 'submitted') AS live_bids,"
    " (SELECT COALESCE(SUM(quantity_pieces), 0) FROM market_auction_bids b"
    "  WHERE b.lot_id = x.id AND b.status = 'submitted') AS demanded_pieces"
    " FROM market_auction_lots x JOIN plants p ON p.id = x.plant_id"
)


@mutation
def add_lot(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    slot_date: str,
    window_start: str,
    window_end: str,
    capacity_pieces: int,
    reserve_cents: int,
    fee_bps: int = 0,
) -> Row:
    code = v.require_code(code, "auction lot code")
    slot = v.parse_date(slot_date, "slot date")
    start = v.require_time(window_start, "window start")
    end = v.require_time(window_end, "window end")
    if end <= start:
        raise ValidationError("auction window end must be after its start")
    capacity = require_pieces(capacity_pieces, "capacity pieces", 1)
    reserve = require_cents(reserve_cents, "reserve cents per piece", 1)
    fee = v.require_strict_int(fee_bps, "fee bps", 0, 5000)
    plant = resolve_plant(db, plant_code, active=True)
    create_row(
        db,
        actor,
        "market_auction_lots",
        "market_auction_lot",
        "auction lot",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "slot_date": slot.isoformat(),
            "window_start": start,
            "window_end": end,
            "capacity_pieces": capacity,
            "reserve_cents": reserve,
            "fee_bps": fee,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_lot(db, code)


def get_lot(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "auction lot")


def list_lots(
    db: Database, status: str | None = None, plant_code: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LOT_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.slot_date, x.code",
        limit,
        ("x.status", cleaned),
        ("p.code", plant_code or None),
    )


@mutation
def open_lot(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "open date")
    lot = get_lot(db, code)
    check_transition(str(lot["status"]), "open", _TRANSITIONS, "auction lot", code)
    if day.isoformat() > str(lot["slot_date"]):
        raise StateError(f"auction lot {code} slots on {lot['slot_date']}; it cannot open on {on}")
    db.execute(
        "UPDATE market_auction_lots SET opened_on = ? WHERE id = ?", (day.isoformat(), lot["id"])
    )
    record_status_change(db, actor, "market_auction_lots", "market_auction_lot", code, lot, "open")
    return get_lot(db, code)


@mutation
def cancel_lot(db: Database, actor: str, code: str, on: str) -> Row:
    v.parse_date(on, "cancel date")
    lot = get_lot(db, code)
    check_transition(str(lot["status"]), "cancelled", _TRANSITIONS, "auction lot", code)
    cursor = db.execute(
        "UPDATE market_auction_bids SET status = 'rejected'"
        " WHERE lot_id = ? AND status = 'submitted'",
        (lot["id"],),
    )
    record_status_change(
        db,
        actor,
        "market_auction_lots",
        "market_auction_lot",
        code,
        lot,
        "cancelled",
        {
            "code": code,
            "from": str(lot["status"]),
            "to": "cancelled",
            "bids_rejected": cursor.rowcount,
            "on": on,
        },
    )
    return get_lot(db, code)
