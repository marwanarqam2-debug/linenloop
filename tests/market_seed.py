"""Seed shapes for the market round: plant, customers, contracts."""

from __future__ import annotations

from conftest import ACTOR, make_contract, make_customer, make_item, make_plant
from linenloop import market_auctions, market_bids, market_portfolio, market_rules
from linenloop.db import Database


def market_world(db: Database) -> None:
    """NORTH plant, HTL-01/HTL-02/HTL-03, SHT-Q at 185c, contracts."""
    make_plant(db)
    make_customer(db)
    make_customer(db, code="HTL-02", name="Second Hotel")
    make_customer(db, code="HTL-03", name="Third Hotel")
    make_item(db)
    make_contract(db)
    make_contract(db, code="C-2", customer_code="HTL-02")
    make_contract(db, code="C-3", customer_code="HTL-03", ends_on="2027-08-15")


def peak_rule(db: Database, code: str = "PEAK-1", **overrides: object) -> None:
    """An active NORTH peak rule: 1.25x inside 1.00x..1.40x guardrails."""
    kwargs: dict[str, object] = {
        "plant_code": "NORTH",
    }
    kwargs.update(overrides)
    market_rules.add_rule(
        db,
        ACTOR,
        code,
        "Peak premium",
        "peak",
        8500,
        30000,
        12500,
        10000,
        14000,
        "2027-06-01",
        **kwargs,  # type: ignore[arg-type]
    )
    market_rules.set_rule_status(db, ACTOR, code, "active")


def open_lot(db: Database, code: str = "LOT-1", **overrides: object) -> None:
    kwargs: dict[str, object] = {"fee_bps": 250}
    kwargs.update(overrides)
    market_auctions.add_lot(
        db,
        ACTOR,
        code,
        "NORTH",
        "2027-06-01",
        "06:00",
        "14:00",
        5000,
        210,
        **kwargs,  # type: ignore[arg-type]
    )
    market_auctions.open_lot(db, ACTOR, code, "2027-05-20")


def bid(
    db: Database,
    code: str,
    customer: str,
    quantity: int,
    price: int,
    lot: str = "LOT-1",
) -> None:
    market_bids.place_bid(db, ACTOR, code, lot, customer, quantity, price, "2027-05-21")


def finalised_snapshot(db: Database, code: str = "PF-1") -> None:
    """Three contracts: healthy, below target, negative margin."""
    market_portfolio.create_snapshot(
        db,
        ACTOR,
        code,
        "2027-06-01",
        "2027-04-01",
        "2027-06-30",
        20000,
        target_margin_bps=2000,
        renewal_window_days=90,
        plant_code="NORTH",
    )
    market_portfolio.add_line(db, ACTOR, code, "C-1", 1200000, 900000, 8000)
    market_portfolio.add_line(db, ACTOR, code, "C-2", 600000, 540000, 4000)
    market_portfolio.add_line(db, ACTOR, code, "C-3", 300000, 330000, 2000)
    market_portfolio.finalise_snapshot(db, ACTOR, code, "2027-07-01")
