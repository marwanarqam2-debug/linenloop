"""Schema migration v58: dynamic pricing and capacity auctions.

The market round prices peak capacity instead of pretending every
piece-day is worth the same. It builds on what already exists --
rate cards and contract overrides resolve the base rental price
(:mod:`linenloop.pricing`), tender buildups cost a bid, elasticity
estimates response -- and adds the three things none of those do:
effective-dated multiplier rules with guardrails over that base
price, a uniform-price auction that allocates scarce peak slots at
one clearing price, and a contract-portfolio snapshot whose margin
and capacity shares reconcile to the cent and the basis point.

Money is integer USD cents, multipliers and margins are basis
points, quantities are whole pieces. A simulation snapshots the
base price, multiplier and clamp it used, so a quoted dynamic price
never moves when a rule is later retired. Auction settlement fees
are apportioned by largest remainder, so fee shares sum to the
pool fee exactly. Nothing here charges a customer: settlement is a
record of what the clearing price obliges, for invoicing elsewhere.
"""

from __future__ import annotations

MARKET_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        58,
        """
        CREATE TABLE market_price_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            customer_id INTEGER REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            item_id INTEGER REFERENCES items(id),
            trigger_kind TEXT NOT NULL,
            min_utilisation_bps INTEGER NOT NULL,
            max_utilisation_bps INTEGER NOT NULL,
            multiplier_bps INTEGER NOT NULL,
            floor_bps INTEGER NOT NULL,
            cap_bps INTEGER NOT NULL,
            min_cents INTEGER,
            max_cents INTEGER,
            priority INTEGER NOT NULL DEFAULT 0,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_market_rules_scope
            ON market_price_rules(status, effective_from, effective_to);
        CREATE TABLE market_demand_signals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            on_date TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            demanded_pieces INTEGER NOT NULL,
            utilisation_bps INTEGER NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (plant_id, on_date)
        );
        CREATE INDEX idx_market_demand_plant
            ON market_demand_signals(plant_id, on_date);
        CREATE TABLE market_price_simulations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            rule_id INTEGER REFERENCES market_price_rules(id),
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            on_date TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            base_cents INTEGER NOT NULL,
            base_source TEXT NOT NULL,
            utilisation_bps INTEGER NOT NULL,
            multiplier_bps INTEGER NOT NULL,
            raw_cents INTEGER NOT NULL,
            final_cents INTEGER NOT NULL,
            clamp_kind TEXT NOT NULL DEFAULT 'none',
            total_cents INTEGER NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_market_simulations_contract
            ON market_price_simulations(contract_id, on_date);
        CREATE TABLE market_auction_lots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            slot_date TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            reserve_cents INTEGER NOT NULL,
            fee_bps INTEGER NOT NULL DEFAULT 0,
            clearing_cents INTEGER,
            allocated_pieces INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            opened_on TEXT NOT NULL DEFAULT '',
            cleared_on TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_market_lots_plant
            ON market_auction_lots(plant_id, slot_date, status);
        CREATE TABLE market_auction_bids (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES market_auction_lots(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            quantity_pieces INTEGER NOT NULL,
            max_price_cents INTEGER NOT NULL,
            allocated_pieces INTEGER NOT NULL DEFAULT 0,
            clearing_cents INTEGER,
            amount_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'submitted',
            submitted_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_market_bids_lot
            ON market_auction_bids(lot_id, status, max_price_cents);
        CREATE TABLE market_auction_settlements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES market_auction_lots(id),
            bid_id INTEGER NOT NULL UNIQUE REFERENCES market_auction_bids(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            quantity_pieces INTEGER NOT NULL,
            clearing_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            net_cents INTEGER NOT NULL,
            settled_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_market_settlements_lot
            ON market_auction_settlements(lot_id, customer_id);
        CREATE TABLE market_portfolio_snapshots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            as_of TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            capacity_pieces INTEGER NOT NULL,
            target_margin_bps INTEGER NOT NULL DEFAULT 2000,
            renewal_window_days INTEGER NOT NULL DEFAULT 90,
            contract_count INTEGER NOT NULL DEFAULT 0,
            revenue_cents INTEGER NOT NULL DEFAULT 0,
            cost_cents INTEGER NOT NULL DEFAULT 0,
            margin_cents INTEGER NOT NULL DEFAULT 0,
            margin_bps INTEGER NOT NULL DEFAULT 0,
            committed_pieces INTEGER NOT NULL DEFAULT 0,
            utilisation_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finalised_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_market_snapshots_asof
            ON market_portfolio_snapshots(as_of, status);
        CREATE TABLE market_portfolio_lines (
            id INTEGER PRIMARY KEY,
            snapshot_id INTEGER NOT NULL
                REFERENCES market_portfolio_snapshots(id),
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            revenue_cents INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            margin_cents INTEGER NOT NULL,
            margin_bps INTEGER NOT NULL,
            committed_pieces INTEGER NOT NULL,
            capacity_share_bps INTEGER NOT NULL DEFAULT 0,
            contract_ends_on TEXT NOT NULL DEFAULT '',
            recommendation TEXT NOT NULL DEFAULT 'review',
            reason TEXT NOT NULL DEFAULT '',
            UNIQUE (snapshot_id, contract_id)
        );
        CREATE INDEX idx_market_portfolio_lines_snapshot
            ON market_portfolio_lines(snapshot_id, margin_bps);
        CREATE TABLE market_scenarios (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            snapshot_id INTEGER NOT NULL
                REFERENCES market_portfolio_snapshots(id),
            name TEXT NOT NULL,
            price_delta_bps INTEGER NOT NULL DEFAULT 0,
            volume_delta_bps INTEGER NOT NULL DEFAULT 0,
            cost_delta_bps INTEGER NOT NULL DEFAULT 0,
            drop_below_margin_bps INTEGER,
            kept_contracts INTEGER NOT NULL DEFAULT 0,
            dropped_contracts INTEGER NOT NULL DEFAULT 0,
            projected_revenue_cents INTEGER NOT NULL DEFAULT 0,
            projected_cost_cents INTEGER NOT NULL DEFAULT 0,
            projected_margin_cents INTEGER NOT NULL DEFAULT 0,
            projected_margin_bps INTEGER NOT NULL DEFAULT 0,
            delta_margin_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            evaluated_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_market_scenarios_snapshot
            ON market_scenarios(snapshot_id, status);
        """,
    ),
)
