"""Auction bids and uniform-price clearing.

A bid names a customer, a quantity of pieces and the most it will
pay per piece. Bids below the lot reserve refuse at placement --
they could never clear, and accepting them would flatter demand.
One live bid per customer per lot keeps allocation and settlement
keys unambiguous; a customer who wants more withdraws and rebids.
A single bid may not exceed the lot's whole capacity.

Clearing is uniform-price: bids fill in descending price order
(ties by placement order) until capacity runs out, the marginal
bid may fill partially, and every allocated piece pays the same
clearing price -- the marginal allocated bid's price when demand
exceeds capacity, the reserve when it does not, so an
undersubscribed slot never charges above the floor the plant
published. Allocated pieces never exceed capacity, and each
bid's amount is allocated pieces times the clearing price, exact.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.market_auctions import get_lot
from linenloop.market_common import (
    audit,
    create_row,
    customer_row,
    fetch_coded,
    list_rows,
    require_cents,
    require_pieces,
    resolve_contract,
    stamp,
)
from linenloop.records import check_transition, record_status_change

BID_STATUSES = ("submitted", "withdrawn", "allocated", "partial", "rejected", "settled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "submitted": ("withdrawn",),
    "withdrawn": (),
    "allocated": (),
    "partial": (),
    "rejected": (),
    "settled": (),
}

_SELECT = (
    "SELECT x.*, l.code AS lot_code, cu.code AS customer_code,"
    " c.code AS contract_code FROM market_auction_bids x"
    " JOIN market_auction_lots l ON l.id = x.lot_id"
    " JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN contracts c ON c.id = x.contract_id"
)


@mutation
def place_bid(
    db: Database,
    actor: str,
    code: str,
    lot_code: str,
    customer_code: str,
    quantity_pieces: int,
    max_price_cents: int,
    submitted_on: str,
    contract_code: str = "",
) -> Row:
    code = v.require_code(code, "auction bid code")
    day = v.parse_date(submitted_on, "submitted date")
    quantity = require_pieces(quantity_pieces, "quantity pieces", 1)
    price = require_cents(max_price_cents, "maximum price cents per piece", 1)
    lot = get_lot(db, lot_code)
    if lot["status"] != "open":
        raise StateError(f"auction lot {lot_code} is {lot['status']}; bids need an open lot")
    if day.isoformat() > str(lot["slot_date"]):
        raise ValidationError(
            f"bid submitted {submitted_on} after lot {lot_code} slots on {lot['slot_date']}"
        )
    if quantity > int(lot["capacity_pieces"]):
        raise ValidationError(
            f"bid quantity {quantity} pieces exceeds lot {lot_code} capacity"
            f" {lot['capacity_pieces']} pieces; over-allocation refused"
        )
    if price < int(lot["reserve_cents"]):
        raise ValidationError(
            f"bid {price} cents per piece is below lot {lot_code} reserve"
            f" {lot['reserve_cents']} cents"
        )
    customer = customer_row(db, customer_code)
    if customer["status"] != "active":
        raise StateError(f"customer {customer_code} is {customer['status']}; bids need active")
    contract_id = None
    if contract_code:
        contract = resolve_contract(db, contract_code)
        if int(contract["customer_id"]) != int(customer["id"]):
            raise ConflictError(
                f"contract {contract_code} belongs to {contract['customer_code']},"
                f" not {customer_code}"
            )
        contract_id = int(contract["id"])
    live = db.query_one(
        "SELECT code FROM market_auction_bids WHERE lot_id = ? AND customer_id = ?"
        " AND status = 'submitted'",
        (lot["id"], customer["id"]),
    )
    if live:
        raise ConflictError(
            f"customer {customer_code} already has live bid {live['code']} on lot"
            f" {lot_code}; withdraw it before rebidding"
        )
    create_row(
        db,
        actor,
        "market_auction_bids",
        "market_auction_bid",
        "auction bid",
        {
            "code": code,
            "lot_id": int(lot["id"]),
            "customer_id": int(customer["id"]),
            "contract_id": contract_id,
            "quantity_pieces": quantity,
            "max_price_cents": price,
            "submitted_on": day.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_bid(db, code)


def get_bid(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "auction bid")


def list_bids(
    db: Database, lot_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BID_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.lot_id, x.max_price_cents DESC, x.id",
        limit,
        ("l.code", lot_code or None),
        ("x.status", cleaned),
    )


@mutation
def withdraw_bid(db: Database, actor: str, code: str) -> Row:
    bid = get_bid(db, code)
    check_transition(str(bid["status"]), "withdrawn", _TRANSITIONS, "auction bid", code)
    record_status_change(
        db, actor, "market_auction_bids", "market_auction_bid", code, bid, "withdrawn"
    )
    return get_bid(db, code)


@mutation
def clear_lot(db: Database, actor: str, code: str, on: str) -> Row:
    """Allocate an open lot at one clearing price; see module docstring."""
    day = v.parse_date(on, "clearing date")
    lot = get_lot(db, code)
    if lot["status"] != "open":
        raise StateError(f"auction lot {code} is {lot['status']}; clearing needs an open lot")
    bids = db.query(
        "SELECT x.*, cu.code AS customer_code FROM market_auction_bids x"
        " JOIN customers cu ON cu.id = x.customer_id"
        " WHERE x.lot_id = ? AND x.status = 'submitted'"
        " ORDER BY x.max_price_cents DESC, x.id",
        (lot["id"],),
    )
    capacity = int(lot["capacity_pieces"])
    demanded = sum(int(bid["quantity_pieces"]) for bid in bids)
    remaining = capacity
    allocations: list[tuple[Row, int]] = []
    for bid in bids:
        allocated = min(int(bid["quantity_pieces"]), remaining)
        allocations.append((bid, allocated))
        remaining -= allocated
    allocated_total = capacity - remaining
    if allocated_total == 0 or demanded <= capacity:
        clearing = int(lot["reserve_cents"])
    else:
        clearing = min(
            int(bid["max_price_cents"]) for bid, allocated in allocations if allocated > 0
        )
    gross = 0
    result: list[Row] = []
    for bid, allocated in allocations:
        amount = allocated * clearing
        gross += amount
        if allocated == 0:
            status = "rejected"
        elif allocated < int(bid["quantity_pieces"]):
            status = "partial"
        else:
            status = "allocated"
        db.execute(
            "UPDATE market_auction_bids SET allocated_pieces = ?, clearing_cents = ?,"
            " amount_cents = ?, status = ? WHERE id = ?",
            (allocated, clearing if allocated else None, amount, status, bid["id"]),
        )
        result.append(
            {
                "bid_code": bid["code"],
                "customer_code": bid["customer_code"],
                "quantity_pieces": int(bid["quantity_pieces"]),
                "allocated_pieces": allocated,
                "max_price_cents": int(bid["max_price_cents"]),
                "clearing_cents": clearing if allocated else 0,
                "amount_cents": amount,
                "status": status,
            }
        )
    db.execute(
        "UPDATE market_auction_lots SET status = 'cleared', clearing_cents = ?,"
        " allocated_pieces = ?, gross_cents = ?, cleared_on = ? WHERE id = ?",
        (clearing, allocated_total, gross, day.isoformat(), lot["id"]),
    )
    audit(
        db,
        actor,
        "market_auction_lot.clear",
        "market_auction_lot",
        int(lot["id"]),
        {
            "code": code,
            "clearing_cents": clearing,
            "allocated_pieces": allocated_total,
            "gross_cents": gross,
            "demanded_pieces": demanded,
        },
    )
    cleared = get_lot(db, code)
    cleared["allocations"] = result
    cleared["demanded_pieces"] = demanded
    return cleared
