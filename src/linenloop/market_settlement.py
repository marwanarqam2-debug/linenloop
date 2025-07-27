"""Auction settlement: what the clearing price obliges, to the cent.

Settling a cleared lot writes one settlement per allocated bid:
quantity, clearing price, gross amount, the lot's fee share and
the net. The fee pool is the lot fee basis points of gross,
rounded once; shares are apportioned across bids by
:func:`linenloop.tenders_common.allocate_exact` (largest
remainder), so fee shares sum to the pool and nets sum to gross
minus the pool -- never a cent created or lost. Settlement is a
record for invoicing elsewhere; it moves no money and creates no
invoice, and a lot settles exactly once.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, ratio_bps, round_div
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.market_auctions import get_lot
from linenloop.market_common import audit, create_row, list_rows, stamp
from linenloop.tenders_common import allocate_exact

_SELECT = (
    "SELECT x.*, l.code AS lot_code, b.code AS bid_code,"
    " cu.code AS customer_code FROM market_auction_settlements x"
    " JOIN market_auction_lots l ON l.id = x.lot_id"
    " JOIN market_auction_bids b ON b.id = x.bid_id"
    " JOIN customers cu ON cu.id = x.customer_id"
)


@mutation
def settle_lot(db: Database, actor: str, code: str, on: str, prefix: str) -> Row:
    day = v.parse_date(on, "settlement date")
    prefix = v.require_code(prefix, "settlement prefix")
    lot = get_lot(db, code)
    if lot["status"] != "cleared":
        raise StateError(f"auction lot {code} is {lot['status']}; settlement needs a cleared lot")
    if int(lot["allocated_pieces"]) == 0:
        raise StateError(f"auction lot {code} allocated nothing; there is nothing to settle")
    bids = db.query(
        "SELECT x.*, cu.code AS customer_code FROM market_auction_bids x"
        " JOIN customers cu ON cu.id = x.customer_id"
        " WHERE x.lot_id = ? AND x.allocated_pieces > 0"
        " AND x.status IN ('allocated', 'partial') ORDER BY x.id",
        (lot["id"],),
    )
    gross = int(lot["gross_cents"])
    fee_pool = bps_amount(gross, int(lot["fee_bps"]))
    shares = (
        allocate_exact(fee_pool, [(str(bid["code"]), int(bid["amount_cents"])) for bid in bids])
        if fee_pool
        else {str(bid["code"]): 0 for bid in bids}
    )
    settlements: list[Row] = []
    for bid in bids:
        amount = int(bid["amount_cents"])
        fee = shares[str(bid["code"])]
        settlement_code = f"{prefix}-{bid['code']}"
        create_row(
            db,
            actor,
            "market_auction_settlements",
            "market_auction_settlement",
            "auction settlement",
            {
                "code": settlement_code,
                "lot_id": int(lot["id"]),
                "bid_id": int(bid["id"]),
                "customer_id": int(bid["customer_id"]),
                "quantity_pieces": int(bid["allocated_pieces"]),
                "clearing_cents": int(bid["clearing_cents"]),
                "amount_cents": amount,
                "fee_cents": fee,
                "net_cents": amount - fee,
                "settled_on": day.isoformat(),
                "created_by": actor,
                "created_at": stamp(),
            },
        )
        db.execute("UPDATE market_auction_bids SET status = 'settled' WHERE id = ?", (bid["id"],))
        settlements.append(
            {
                "code": settlement_code,
                "bid_code": bid["code"],
                "customer_code": bid["customer_code"],
                "quantity_pieces": int(bid["allocated_pieces"]),
                "clearing_cents": int(bid["clearing_cents"]),
                "amount_cents": amount,
                "fee_cents": fee,
                "net_cents": amount - fee,
            }
        )
    db.execute(
        "UPDATE market_auction_lots SET status = 'settled', settled_on = ? WHERE id = ?",
        (day.isoformat(), lot["id"]),
    )
    audit(
        db,
        actor,
        "market_auction_lot.settle",
        "market_auction_lot",
        int(lot["id"]),
        {
            "code": code,
            "gross_cents": gross,
            "fee_cents": fee_pool,
            "net_cents": gross - fee_pool,
            "settlements": len(settlements),
        },
    )
    return {
        "lot_code": code,
        "status": "settled",
        "settled_on": day.isoformat(),
        "allocated_pieces": int(lot["allocated_pieces"]),
        "clearing_cents": int(lot["clearing_cents"] or 0),
        "gross_cents": gross,
        "fee_cents": fee_pool,
        "net_cents": gross - fee_pool,
        "settlements": settlements,
    }


def list_settlements(
    db: Database,
    lot_code: str | None = None,
    customer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(
        db,
        _SELECT,
        "x.id",
        limit,
        ("l.code", lot_code or None),
        ("cu.code", customer_code or None),
    )


def auction_report(
    db: Database, period_start: str, period_end: str, plant_code: str | None = None
) -> Row:
    """Capacity, allocation and gross for lots slotting in a period."""
    start, end = v.parse_period(period_start, period_end)
    lots = db.query(
        "SELECT x.*, p.code AS plant_code FROM market_auction_lots x"
        " JOIN plants p ON p.id = x.plant_id"
        " WHERE x.slot_date >= ? AND x.slot_date <= ?"
        " AND (? IS NULL OR p.code = ?) ORDER BY x.slot_date, x.code",
        (start.isoformat(), end.isoformat(), plant_code or None, plant_code or None),
    )
    capacity = sum(int(lot["capacity_pieces"]) for lot in lots)
    allocated = sum(int(lot["allocated_pieces"]) for lot in lots)
    gross = sum(int(lot["gross_cents"]) for lot in lots)
    settled = sum(int(lot["gross_cents"]) for lot in lots if lot["status"] == "settled")
    by_status: dict[str, int] = {}
    for lot in lots:
        by_status[str(lot["status"])] = by_status.get(str(lot["status"]), 0) + 1
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "plant_code": plant_code or "",
        "lots": len(lots),
        "capacity_pieces": capacity,
        "allocated_pieces": allocated,
        "utilisation_bps": ratio_bps(allocated, capacity),
        "gross_cents": gross,
        "settled_gross_cents": settled,
        "average_clearing_cents": round_div(gross, allocated) if allocated else 0,
        "by_status": [
            {"status": status, "lots": count} for status, count in sorted(by_status.items())
        ],
    }
