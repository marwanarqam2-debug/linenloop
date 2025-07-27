"""Market command group: pricing rules, demand, quotes, auctions.

Money flags are integer cents and multipliers basis points, named
so (``--reserve-cents``, ``--multiplier-bps``), because a dynamic
price must be reproducible to the cent from the command line.
Exit 1 is the negative answer: a quote or simulation whose price
the guardrails had to clamp. Dates decisions depend on are
explicit flags; nothing reads the clock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import market_auctions, market_bids, market_pricing, market_rules
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.cli.market_ops import register_ops
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ru, pr, au, bd = market_rules, market_pricing, market_auctions, market_bids


def _rule_add(db: Database, a: Args) -> Result:
    result = ru.add_rule(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.trigger,
        a.min_utilisation_bps,
        a.max_utilisation_bps,
        a.multiplier_bps,
        a.floor_bps,
        a.cap_bps,
        a.effective_from,
        plant_code=a.plant or "",
        customer_code=a.customer or "",
        contract_code=a.contract or "",
        item_code=a.item or "",
        min_cents=a.min_cents if a.min_cents >= 0 else None,
        max_cents=a.max_cents if a.max_cents >= 0 else None,
        priority=a.priority,
        effective_to=a.effective_to or "",
    )
    return result, 0


def _quote(db: Database, a: Args) -> Result:
    result = pr.quote_price(
        db,
        a.contract,
        a.item,
        a.on,
        a.quantity,
        a.utilisation_bps if a.utilisation_bps >= 0 else None,
        strict=a.strict,
    )
    return result, 1 if result["clamp_kind"] != "none" else 0


def _simulate(db: Database, a: Args) -> Result:
    result = pr.simulate_price(
        db,
        c.actor_from(a),
        a.code,
        a.contract,
        a.item,
        a.on,
        a.quantity,
        a.utilisation_bps if a.utilisation_bps >= 0 else None,
        strict=a.strict,
    )
    return result, 1 if result["clamp_kind"] != "none" else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "market",
        "dynamic pricing, capacity auctions and contract portfolio optimisation",
    )
    c.register_table(
        group,
        {
            "rule-add": (
                "draft a dynamic pricing rule (multiplier and guardrails in bps)",
                _rule_add,
                c.spec(
                    "code! name! trigger! min-utilisation-bps:int!",
                    "max-utilisation-bps:int! multiplier-bps:int! floor-bps:int!",
                    "cap-bps:int! effective-from! plant customer contract item",
                    "min-cents:int=-1 max-cents:int=-1 priority:int=0 effective-to",
                ),
            ),
            "rule-list": (
                "dynamic pricing rules",
                call(ru.list_rules, "status", "trigger", "limit"),
                c.spec("status trigger @limit"),
            ),
            "rule-show": (
                "one dynamic pricing rule",
                call(ru.get_rule, "code"),
                c.spec("=code"),
            ),
            "rule-activate": (
                "activate a draft pricing rule",
                lambda db, a: (ru.set_rule_status(db, c.actor_from(a), a.code, "active"), 0),
                c.spec("=code"),
            ),
            "rule-retire": (
                "retire a pricing rule",
                lambda db, a: (ru.set_rule_status(db, c.actor_from(a), a.code, "retired"), 0),
                c.spec("=code"),
            ),
            "demand-record": (
                "record one plant-day demand signal",
                call(
                    ru.record_demand,
                    "code",
                    "plant",
                    "on",
                    "capacity_pieces",
                    "demanded_pieces",
                    actor=True,
                    kw={"source": "source"},
                ),
                c.spec(
                    "code! plant! on! capacity-pieces:int! demanded-pieces:int!",
                    "source:default=manual",
                ),
            ),
            "demand-list": (
                "demand signals by plant-day",
                call(ru.list_demand, "plant", "limit"),
                c.spec("plant @limit"),
            ),
            "price-quote": (
                "dynamic price for a contract item (exit 1 when clamped)",
                _quote,
                c.spec(
                    "contract! item! on! quantity:int! utilisation-bps:int=-1",
                    "strict:flag",
                ),
            ),
            "price-simulate": (
                "record a dynamic price simulation (exit 1 when clamped)",
                _simulate,
                c.spec(
                    "code! contract! item! on! quantity:int!",
                    "utilisation-bps:int=-1 strict:flag",
                ),
            ),
            "simulation-list": (
                "recorded price simulations",
                call(pr.list_simulations, "contract", "limit"),
                c.spec("contract @limit"),
            ),
            "simulation-show": (
                "one recorded price simulation",
                call(pr.get_simulation, "code"),
                c.spec("=code"),
            ),
            "lot-add": (
                "draft a capacity auction lot for a peak slot",
                call(
                    au.add_lot,
                    "code",
                    "plant",
                    "slot_date",
                    "window_start",
                    "window_end",
                    "capacity_pieces",
                    "reserve_cents",
                    actor=True,
                    kw={"fee_bps": "fee_bps"},
                ),
                c.spec(
                    "code! plant! slot-date! window-start! window-end!",
                    "capacity-pieces:int! reserve-cents:int! fee-bps:int=0",
                ),
            ),
            "lot-list": (
                "capacity auction lots",
                call(au.list_lots, "status", "plant", "limit"),
                c.spec("status plant @limit"),
            ),
            "lot-show": (
                "one capacity auction lot with live demand",
                call(au.get_lot, "code"),
                c.spec("=code"),
            ),
            "lot-open": (
                "open a draft lot for bidding",
                call(au.open_lot, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "lot-cancel": (
                "cancel a lot and reject its live bids",
                call(au.cancel_lot, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "bid-place": (
                "bid for peak capacity (refused below reserve)",
                call(
                    bd.place_bid,
                    "code",
                    "lot",
                    "customer",
                    "quantity_pieces",
                    "max_price_cents",
                    "submitted_on",
                    actor=True,
                    kw={"contract_code": "contract"},
                ),
                c.spec(
                    "code! lot! customer! quantity-pieces:int!",
                    "max-price-cents:int! submitted-on! contract",
                ),
            ),
            "bid-list": (
                "auction bids, highest price first",
                call(bd.list_bids, "lot", "status", "limit"),
                c.spec("lot status @limit"),
            ),
            "bid-withdraw": (
                "withdraw a live bid",
                call(bd.withdraw_bid, "code", actor=True),
                c.spec("=code"),
            ),
        },
    )
    register_ops(group)
