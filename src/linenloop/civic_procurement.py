"""Procurement framework lots, bids, scoring and award.

A lot states its evaluation in numbers before any bid arrives:
price, quality and social-value weights in basis points summing
to exactly 10000, an estimate, and a closing date. A bid carries
its price and its assessed quality and social-value scores, also
basis points. Evaluation derives the price score from the lowest
compliant price (``lowest / price``, so the cheapest compliant
bid scores 10000 and no bid scores past it), weights the three
scores with one rounding, and ranks compliant bids by total, then
price, then code -- deterministic, so re-running evaluation can
never reshuffle an award. The award is second-person against
whoever created the lot and may only go to the top-ranked
compliant bid; compliant losers are marked as such, and the
saving against estimate is stated signed, because an award above
estimate is a fact to report, not to hide.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    authority_code,
    ratio_bps,
    reference_code,
    require_bps,
    require_cents,
    require_second_person,
    round_div,
    stamp,
)
from linenloop.civic_frameworks import optional_framework_id
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_child_rows, move_status

LOT_STATUSES = ("draft", "open", "evaluating", "awarded", "cancelled")
_LOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("evaluating", "cancelled"),
    "evaluating": ("awarded", "cancelled"),
    "awarded": (),
    "cancelled": (),
}
LOT_MOVE_KINDS = ("open", "evaluate", "cancel")
BID_STATUSES = ("submitted", "compliant", "non_compliant", "withdrawn", "winner", "loser")
_BID_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "submitted": ("compliant", "non_compliant", "withdrawn"),
    "compliant": ("non_compliant", "withdrawn"),
    "non_compliant": (),
    "withdrawn": (),
    "winner": (),
    "loser": (),
}

_SELECT = (
    "SELECT x.*, f.code AS framework_code FROM civic_lots x"
    " LEFT JOIN civic_frameworks f ON f.id = x.framework_id"
)
_BID_SELECT = (
    "SELECT x.*, l.code AS lot_code FROM civic_bids x JOIN civic_lots l ON l.id = x.lot_id"
)


@mutation
def add_lot(
    db: Database,
    actor: str,
    code: str,
    name: str,
    authority: str,
    category: str,
    estimated_cents: int,
    price_weight_bps: int,
    closes_on: str,
    quality_weight_bps: int = 0,
    social_weight_bps: int = 0,
    framework_code: str = "",
) -> Row:
    code = v.require_code(code, "lot code")
    price_w = require_bps(price_weight_bps, "price weight bps")
    quality_w = require_bps(quality_weight_bps, "quality weight bps")
    social_w = require_bps(social_weight_bps, "social weight bps")
    if price_w == 0:
        raise ValidationError("price weight bps must be at least 1: price always counts")
    if price_w + quality_w + social_w != 10000:
        raise ValidationError(
            f"lot weights sum to {price_w + quality_w + social_w} bps, not 10000;"
            " state the whole evaluation"
        )
    create_coded(
        db,
        actor,
        "civic_lots",
        "civic_lot",
        "procurement lot",
        {
            "code": code,
            "name": v.require_text(name, "lot name"),
            "authority_code": authority_code(authority),
            "framework_id": optional_framework_id(db, framework_code),
            "category": reference_code(category, "lot category"),
            "estimated_cents": require_cents(estimated_cents, "estimated cents", 1),
            "price_weight_bps": price_w,
            "quality_weight_bps": quality_w,
            "social_weight_bps": social_w,
            "closes_on": v.parse_date(closes_on, "closes on").isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_lot(db, code)


def _lot_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "procurement lot")


def lot_bids(db: Database, lot_id: int) -> list[Row]:
    bids = list_child_rows(db, "civic_bids", "lot_id", lot_id, 10000)
    return sorted(
        bids,
        key=lambda bid: (
            int(bid["rank_no"]) == 0,
            int(bid["rank_no"]),
            int(bid["price_cents"]),
            str(bid["code"]),
        ),
    )


def get_lot(db: Database, code: str) -> Row:
    lot = _lot_row(db, code)
    lot["bids"] = lot_bids(db, int(lot["id"]))
    lot["bid_count"] = len(lot["bids"])
    lot["compliant_count"] = sum(1 for bid in lot["bids"] if bid["status"] == "compliant")
    saving = int(lot["estimated_cents"]) - int(lot["awarded_cents"])
    lot["saving_cents"] = saving if lot["status"] == "awarded" else 0
    lot["saving_bps"] = ratio_bps(lot["saving_cents"], int(lot["estimated_cents"]))
    return lot


def _evaluate(db: Database, actor: str, lot: Row, code: str, day: str) -> None:
    bids = lot_bids(db, int(lot["id"]))
    compliant = [bid for bid in bids if bid["status"] == "compliant"]
    if not compliant:
        raise StateError(f"lot {code} has no compliant bids; there is nothing to evaluate")
    lowest = min(int(bid["price_cents"]) for bid in compliant)
    scored: list[tuple[int, int, str, int, int]] = []
    for bid in compliant:
        price_score = min(10000, ratio_bps(lowest, int(bid["price_cents"])))
        total = round_div(
            price_score * int(lot["price_weight_bps"])
            + int(bid["quality_bps"]) * int(lot["quality_weight_bps"])
            + int(bid["social_bps"]) * int(lot["social_weight_bps"]),
            10000,
        )
        scored.append(
            (total, int(bid["price_cents"]), str(bid["code"]), int(bid["id"]), price_score)
        )
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    for rank, (total, _price, _bid_code, bid_id, price_score) in enumerate(scored, start=1):
        db.execute(
            "UPDATE civic_bids SET price_score_bps = ?, total_score_bps = ?,"
            " rank_no = ? WHERE id = ?",
            (price_score, total, rank, bid_id),
        )
    db.execute(
        "UPDATE civic_bids SET price_score_bps = 0, total_score_bps = 0, rank_no = 0"
        " WHERE lot_id = ? AND status <> 'compliant'",
        (lot["id"],),
    )
    if lot["status"] == "open":
        move_status(
            db,
            actor,
            "civic_lots",
            "civic_lot",
            "procurement lot",
            lot,
            "evaluating",
            _LOT_TRANSITIONS,
            extra={"evaluated_on": day},
        )
    else:
        db.execute("UPDATE civic_lots SET evaluated_on = ? WHERE id = ?", (day, lot["id"]))
        audit_row(
            db,
            actor,
            "civic_lot.evaluate",
            "civic_lot",
            int(lot["id"]),
            {"code": code, "compliant_bids": len(compliant), "on": day},
        )


@mutation
def move_lot(db: Database, actor: str, code: str, kind: str, on: str = "") -> Row:
    """Open, evaluate or cancel one lot; evaluation dates explicit."""
    move = v.require_choice(kind, LOT_MOVE_KINDS, "lot move kind")
    lot = _lot_row(db, code)
    if move == "evaluate":
        if lot["status"] not in ("open", "evaluating"):
            raise StateError(f"lot {code} is {lot['status']}; evaluation needs an open lot")
        if not on:
            raise ValidationError("lot evaluate needs an explicit --on date")
        day = v.parse_date(on, "evaluated date").isoformat()
        _evaluate(db, actor, lot, code, day)
    else:
        move_status(
            db,
            actor,
            "civic_lots",
            "civic_lot",
            "procurement lot",
            lot,
            "open" if move == "open" else "cancelled",
            _LOT_TRANSITIONS,
        )
    return get_lot(db, code)


@mutation
def add_bid(
    db: Database,
    actor: str,
    code: str,
    lot_code: str,
    bidder_code: str,
    bidder_name: str,
    price_cents: int,
    submitted_on: str,
    quality_bps: int = 0,
    social_bps: int = 0,
) -> Row:
    code = v.require_code(code, "bid code")
    bidder = reference_code(bidder_code, "bidder code")
    day = v.parse_date(submitted_on, "submitted date")
    lot = _lot_row(db, lot_code)
    if lot["status"] != "open":
        raise StateError(f"lot {lot_code} is {lot['status']}; bids need an open lot")
    if day.isoformat() > str(lot["closes_on"]):
        raise ValidationError(f"bid submitted {day} after lot {lot_code} closed {lot['closes_on']}")
    live = db.query_one(
        "SELECT code FROM civic_bids WHERE lot_id = ? AND bidder_code = ?"
        " AND status IN ('submitted', 'compliant')",
        (lot["id"], bidder),
    )
    if live:
        raise ConflictError(
            f"bidder {bidder} already has live bid {live['code']} on lot {lot_code}"
        )
    create_coded(
        db,
        actor,
        "civic_bids",
        "civic_bid",
        "bid",
        {
            "code": code,
            "lot_id": int(lot["id"]),
            "bidder_code": bidder,
            "bidder_name": v.require_text(bidder_name, "bidder name"),
            "price_cents": require_cents(price_cents, "bid price cents", 1),
            "quality_bps": require_bps(quality_bps, "quality bps"),
            "social_bps": require_bps(social_bps, "social bps"),
            "submitted_on": day.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return fetch_coded_row(db, _BID_SELECT, code, "bid")


@mutation
def move_bid(db: Database, actor: str, code: str, status: str) -> Row:
    """Mark a bid compliant, non-compliant or withdrawn (lot open)."""
    bid = fetch_coded_row(db, _BID_SELECT, code, "bid")
    lot = _lot_row(db, str(bid["lot_code"]))
    if lot["status"] != "open":
        raise StateError(
            f"lot {bid['lot_code']} is {lot['status']}; bid compliance is settled before evaluation"
        )
    move_status(db, actor, "civic_bids", "civic_bid", "bid", bid, status, _BID_TRANSITIONS)
    return fetch_coded_row(db, _BID_SELECT, code, "bid")


@mutation
def award_lot(db: Database, actor: str, code: str, bid_code: str, on: str) -> Row:
    """Award to the top-ranked compliant bid, second-person."""
    day = v.parse_date(on, "awarded date").isoformat()
    lot = _lot_row(db, code)
    if lot["status"] != "evaluating":
        raise StateError(f"lot {code} is {lot['status']}; award needs an evaluated lot")
    require_second_person(actor, str(lot["created_by"]), f"lot {code} award")
    bid = fetch_coded_row(db, _BID_SELECT, bid_code, "bid")
    if int(bid["lot_id"]) != int(lot["id"]):
        raise ValidationError(f"bid {bid_code} does not belong to lot {code}")
    if bid["status"] != "compliant" or int(bid["rank_no"]) != 1:
        raise ConflictError(
            f"bid {bid_code} is not the top-ranked compliant bid on lot {code}"
            f" (status {bid['status']}, rank {bid['rank_no']})"
        )
    db.execute(
        "UPDATE civic_bids SET status = 'loser' WHERE lot_id = ? AND status = 'compliant'"
        " AND id <> ?",
        (lot["id"], bid["id"]),
    )
    db.execute("UPDATE civic_bids SET status = 'winner' WHERE id = ?", (bid["id"],))
    move_status(
        db,
        actor,
        "civic_lots",
        "civic_lot",
        "procurement lot",
        lot,
        "awarded",
        _LOT_TRANSITIONS,
        {"code": code, "bid_code": bid_code, "awarded_cents": int(bid["price_cents"])},
        extra={
            "awarded_bid_code": bid_code,
            "awarded_cents": int(bid["price_cents"]),
            "awarded_by": actor,
            "awarded_on": day,
        },
    )
    return get_lot(db, code)
