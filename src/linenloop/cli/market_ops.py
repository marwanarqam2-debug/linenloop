"""Market operations leaves: clearing, settlement, portfolio, scenarios.

Shares the ``market`` group registered in :mod:`linenloop.cli.market`.
Exit 1 is the negative answer: a lot that cleared allocating
nothing, renewal candidates that need renegotiation or exit, a
concentrated portfolio, an overview with stranded lots.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    market_bids,
    market_overview,
    market_portfolio,
    market_portfolio_analysis,
    market_scenarios,
    market_settlement,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
bd, st, pf, pfa, sc, ov = (
    market_bids,
    market_settlement,
    market_portfolio,
    market_portfolio_analysis,
    market_scenarios,
    market_overview,
)


def _clear(db: Database, a: Args) -> Result:
    result = bd.clear_lot(db, c.actor_from(a), a.code, a.on)
    return result, 1 if result["allocated_pieces"] == 0 else 0


def _candidates(db: Database, a: Args) -> Result:
    rows = pfa.renewal_candidates(db, a.code)
    negative = any(row["recommendation"] in ("renegotiate", "exit") for row in rows)
    return rows, 1 if negative else 0


def _scenario_create(db: Database, a: Args) -> Result:
    result = sc.create_scenario(
        db,
        c.actor_from(a),
        a.code,
        a.snapshot,
        a.name,
        price_delta_bps=a.price_delta_bps,
        volume_delta_bps=a.volume_delta_bps,
        cost_delta_bps=a.cost_delta_bps,
        drop_below_margin_bps=(
            a.drop_below_margin_bps if a.drop_below_margin_bps > -10000 else None
        ),
    )
    return result, 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "lot-clear": (
                "clear an open lot at one uniform price (exit 1 if nothing allocated)",
                _clear,
                c.spec("=code on!"),
            ),
            "lot-settle": (
                "settle a cleared lot, fee apportioned exactly",
                call(st.settle_lot, "code", "on", "prefix", actor=True),
                c.spec("=code on! prefix!"),
            ),
            "settlement-list": (
                "auction settlements",
                call(st.list_settlements, "lot", "customer", "limit"),
                c.spec("lot customer @limit"),
            ),
            "auction-report": (
                "auction capacity, allocation and gross for a period",
                call(st.auction_report, "period_start", "period_end", "plant"),
                c.spec("@period plant"),
            ),
            "portfolio-create": (
                "draft a contract portfolio snapshot",
                call(
                    pf.create_snapshot,
                    "code",
                    "as_of",
                    "period_start",
                    "period_end",
                    "capacity_pieces",
                    actor=True,
                    kw={
                        "target_margin_bps": "target_margin_bps",
                        "renewal_window_days": "renewal_window_days",
                        "plant_code": "plant",
                    },
                ),
                c.spec(
                    "code! as-of! @period capacity-pieces:int!",
                    "target-margin-bps:int=2000 renewal-window-days:int=90 plant",
                ),
            ),
            "portfolio-line-add": (
                "add one contract's economics to a draft snapshot",
                call(
                    pf.add_line,
                    "snapshot",
                    "contract",
                    "revenue_cents",
                    "cost_cents",
                    "committed_pieces",
                    actor=True,
                ),
                c.spec(
                    "snapshot! contract! revenue-cents:int! cost-cents:int!",
                    "committed-pieces:int!",
                ),
            ),
            "portfolio-finalise": (
                "finalise a snapshot: totals, shares, recommendations",
                call(pf.finalise_snapshot, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "portfolio-list": (
                "contract portfolio snapshots",
                call(pf.list_snapshots, "status", "limit"),
                c.spec("status @limit"),
            ),
            "portfolio-show": (
                "one portfolio snapshot with its contract lines",
                call(pf.get_snapshot, "code"),
                c.spec("=code"),
            ),
            "portfolio-analyse": (
                "margin bands and concentration (exit 1 when concentrated)",
                call(pfa.analyse_portfolio, "code", negative_key="concentrated"),
                c.spec("=code"),
            ),
            "renewal-candidates": (
                "contracts to renew, renegotiate or exit (exit 1 on action needed)",
                _candidates,
                c.spec("=code"),
            ),
            "scenario-create": (
                "draft a price/volume/cost scenario on a snapshot",
                _scenario_create,
                c.spec(
                    "code! snapshot! name! price-delta-bps:int=0",
                    "volume-delta-bps:int=0 cost-delta-bps:int=0",
                    "drop-below-margin-bps:int=-10001",
                ),
            ),
            "scenario-evaluate": (
                "evaluate a draft scenario against its snapshot",
                call(sc.evaluate_scenario, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "scenario-list": (
                "portfolio scenarios",
                call(sc.list_scenarios, "snapshot", "limit"),
                c.spec("snapshot @limit"),
            ),
            "scenario-show": (
                "one portfolio scenario",
                call(sc.get_scenario, "code"),
                c.spec("=code"),
            ),
            "scenario-compare": (
                "compare two evaluated scenarios on one snapshot",
                call(sc.compare_scenarios, "code", "other"),
                c.spec("=code other!"),
            ),
            "overview": (
                "market readiness digest (exit 1 on stranded lots)",
                call(ov.market_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
