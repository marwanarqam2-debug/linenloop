"""Doctor checks for the market round.

Failures are broken invariants the domain enforces on write -- a
multiplier outside its guardrails, a simulation total that is not
final price times quantity, a lot allocated beyond capacity or
whose gross disagrees with its bids, a bid below reserve or whose
amount is not allocated pieces times clearing price, settlements
whose fee and net do not sum to the amount, a finalised snapshot
that does not reconcile to its lines, capacity shares that do not
sum to 10000, an evaluated scenario whose margin is not revenue
minus cost. Warnings are states an operator should clear: lots
open past their slot date, cleared lots awaiting settlement,
draft rules and snapshots never finished.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "market_price_rules",
        "market_rule_guardrails",
        "SELECT COUNT(*) AS n FROM market_price_rules"
        " WHERE floor_bps > cap_bps OR multiplier_bps < floor_bps"
        " OR multiplier_bps > cap_bps OR min_utilisation_bps > max_utilisation_bps"
        " OR (min_cents IS NOT NULL AND max_cents IS NOT NULL AND min_cents > max_cents)",
        "price rule multipliers sit inside their guardrails",
        "{n} price rule(s) breaching their guardrails",
    ),
    fail(
        "market_price_simulations",
        "market_simulation_totals",
        "SELECT COUNT(*) AS n FROM market_price_simulations"
        " WHERE total_cents <> final_cents * quantity OR quantity <= 0"
        " OR base_cents < 0 OR raw_cents < 0 OR final_cents < 0",
        "simulation totals are final price times quantity",
        "{n} price simulation(s) with inexact totals",
    ),
    fail(
        "market_demand_signals",
        "market_demand_bounds",
        "SELECT COUNT(*) AS n FROM market_demand_signals"
        " WHERE capacity_pieces <= 0 OR demanded_pieces < 0 OR utilisation_bps < 0",
        "demand signals carry positive capacity",
        "{n} demand signal(s) with impossible bounds",
    ),
    fail(
        "market_auction_lots",
        "market_lot_over_allocation",
        "SELECT COUNT(*) AS n FROM market_auction_lots"
        " WHERE allocated_pieces > capacity_pieces OR allocated_pieces < 0",
        "no lot is allocated beyond its capacity",
        "{n} auction lot(s) allocated beyond capacity",
    ),
    fail(
        "market_auction_lots",
        "market_lot_gross",
        "SELECT COUNT(*) AS n FROM market_auction_lots l"
        " WHERE l.status IN ('cleared', 'settled') AND ("
        " l.allocated_pieces <> COALESCE((SELECT SUM(allocated_pieces)"
        "  FROM market_auction_bids b WHERE b.lot_id = l.id), 0)"
        " OR l.gross_cents <> COALESCE((SELECT SUM(amount_cents)"
        "  FROM market_auction_bids b WHERE b.lot_id = l.id), 0))",
        "cleared lot totals match their bids",
        "{n} cleared lot(s) whose totals do not match their bids",
    ),
    fail(
        "market_auction_bids",
        "market_bid_reserve",
        "SELECT COUNT(*) AS n FROM market_auction_bids b"
        " JOIN market_auction_lots l ON l.id = b.lot_id"
        " WHERE b.status IN ('submitted', 'allocated', 'partial', 'settled')"
        " AND b.max_price_cents < l.reserve_cents",
        "no live bid sits below its lot reserve",
        "{n} bid(s) below reserve",
    ),
    fail(
        "market_auction_bids",
        "market_bid_amounts",
        "SELECT COUNT(*) AS n FROM market_auction_bids"
        " WHERE allocated_pieces > quantity_pieces"
        " OR (allocated_pieces > 0 AND amount_cents <> allocated_pieces * clearing_cents)"
        " OR (allocated_pieces = 0 AND amount_cents <> 0)",
        "bid amounts are allocated pieces times clearing price",
        "{n} bid(s) with inexact amounts",
    ),
    fail(
        "market_auction_settlements",
        "market_settlement_splits",
        "SELECT COUNT(*) AS n FROM market_auction_settlements"
        " WHERE amount_cents <> quantity_pieces * clearing_cents"
        " OR fee_cents + net_cents <> amount_cents OR fee_cents < 0",
        "settlement fee and net sum to the amount",
        "{n} settlement(s) whose fee and net do not reconcile",
    ),
    fail(
        "market_auction_settlements",
        "market_settlement_totals",
        "SELECT COUNT(*) AS n FROM market_auction_lots l"
        " WHERE l.status = 'settled' AND l.gross_cents <> COALESCE("
        " (SELECT SUM(amount_cents) FROM market_auction_settlements s"
        "  WHERE s.lot_id = l.id), 0)",
        "settled lot gross matches its settlements",
        "{n} settled lot(s) whose gross does not match settlements",
    ),
    fail(
        "market_portfolio_snapshots",
        "market_snapshot_reconciliation",
        "SELECT COUNT(*) AS n FROM market_portfolio_snapshots s"
        " WHERE s.status = 'finalised' AND ("
        " s.contract_count <> (SELECT COUNT(*) FROM market_portfolio_lines l"
        "  WHERE l.snapshot_id = s.id)"
        " OR s.revenue_cents <> COALESCE((SELECT SUM(revenue_cents)"
        "  FROM market_portfolio_lines l WHERE l.snapshot_id = s.id), 0)"
        " OR s.cost_cents <> COALESCE((SELECT SUM(cost_cents)"
        "  FROM market_portfolio_lines l WHERE l.snapshot_id = s.id), 0)"
        " OR s.margin_cents <> s.revenue_cents - s.cost_cents"
        " OR s.committed_pieces > s.capacity_pieces)",
        "finalised snapshots reconcile to their lines within capacity",
        "{n} portfolio snapshot(s) that do not reconcile",
    ),
    fail(
        "market_portfolio_lines",
        "market_line_margins",
        "SELECT COUNT(*) AS n FROM market_portfolio_lines"
        " WHERE margin_cents <> revenue_cents - cost_cents OR revenue_cents <= 0",
        "portfolio line margins are revenue minus cost",
        "{n} portfolio line(s) with inexact margins",
    ),
    fail(
        "market_portfolio_lines",
        "market_capacity_shares",
        "SELECT COUNT(*) AS n FROM market_portfolio_snapshots s"
        " WHERE s.status = 'finalised' AND s.committed_pieces > 0 AND 10000 <>"
        " COALESCE((SELECT SUM(capacity_share_bps) FROM market_portfolio_lines l"
        "  WHERE l.snapshot_id = s.id), 0)",
        "capacity shares sum to 10000 basis points",
        "{n} snapshot(s) whose capacity shares do not sum to 10000",
    ),
    fail(
        "market_scenarios",
        "market_scenario_margins",
        "SELECT COUNT(*) AS n FROM market_scenarios"
        " WHERE status = 'evaluated' AND projected_margin_cents <>"
        " projected_revenue_cents - projected_cost_cents",
        "evaluated scenario margins are revenue minus cost",
        "{n} scenario(s) with inexact projected margins",
    ),
    warn(
        "market_auction_lots",
        "market_lots_open_past_slot",
        "SELECT COUNT(*) AS n FROM market_auction_lots"
        " WHERE status = 'open' AND slot_date < date('now')",
        "no auction lots open past their slot date",
        "{n} auction lot(s) open past their slot date",
    ),
    warn(
        "market_auction_lots",
        "market_lots_cleared_unsettled",
        "SELECT COUNT(*) AS n FROM market_auction_lots WHERE status = 'cleared'",
        "no cleared lots awaiting settlement",
        "{n} cleared lot(s) awaiting settlement",
    ),
    warn(
        "market_price_rules",
        "market_rules_draft",
        "SELECT COUNT(*) AS n FROM market_price_rules WHERE status = 'draft'",
        "no price rules left in draft",
        "{n} price rule(s) left in draft",
    ),
    warn(
        "market_portfolio_snapshots",
        "market_snapshots_draft",
        "SELECT COUNT(*) AS n FROM market_portfolio_snapshots WHERE status = 'draft'",
        "no portfolio snapshots left in draft",
        "{n} portfolio snapshot(s) left in draft",
    ),
)


def market_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
