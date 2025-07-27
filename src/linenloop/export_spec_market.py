"""Market tables. Composed into the snapshot spec (export v53).

Parents before children so import satisfies foreign keys: price
rules and demand signals, simulations, auction lots, bids and
settlements, portfolio snapshots and their lines, then scenarios.
Every column travels -- prices and settlements are the record, and
there are no credentials in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "market_price_rules": column_tuple(
        "id code name plant_id customer_id contract_id item_id trigger_kind "
        "min_utilisation_bps max_utilisation_bps multiplier_bps floor_bps cap_bps "
        "min_cents max_cents priority effective_from effective_to status "
        "created_by created_at"
    ),
    "market_demand_signals": column_tuple(
        "id code plant_id on_date capacity_pieces demanded_pieces utilisation_bps "
        "source created_by created_at"
    ),
    "market_price_simulations": column_tuple(
        "id code rule_id contract_id item_id on_date quantity base_cents base_source "
        "utilisation_bps multiplier_bps raw_cents final_cents clamp_kind total_cents "
        "created_by created_at"
    ),
    "market_auction_lots": column_tuple(
        "id code plant_id slot_date window_start window_end capacity_pieces "
        "reserve_cents fee_bps clearing_cents allocated_pieces gross_cents status "
        "opened_on cleared_on settled_on created_by created_at"
    ),
    "market_auction_bids": column_tuple(
        "id code lot_id customer_id contract_id quantity_pieces max_price_cents "
        "allocated_pieces clearing_cents amount_cents status submitted_on "
        "created_by created_at"
    ),
    "market_auction_settlements": column_tuple(
        "id code lot_id bid_id customer_id quantity_pieces clearing_cents "
        "amount_cents fee_cents net_cents settled_on created_by created_at"
    ),
    "market_portfolio_snapshots": column_tuple(
        "id code as_of period_start period_end plant_id capacity_pieces "
        "target_margin_bps renewal_window_days contract_count revenue_cents "
        "cost_cents margin_cents margin_bps committed_pieces utilisation_bps "
        "status created_by created_at finalised_on"
    ),
    "market_portfolio_lines": column_tuple(
        "id snapshot_id contract_id customer_id revenue_cents cost_cents "
        "margin_cents margin_bps committed_pieces capacity_share_bps "
        "contract_ends_on recommendation reason"
    ),
    "market_scenarios": column_tuple(
        "id code snapshot_id name price_delta_bps volume_delta_bps cost_delta_bps "
        "drop_below_margin_bps kept_contracts dropped_contracts "
        "projected_revenue_cents projected_cost_cents projected_margin_cents "
        "projected_margin_bps delta_margin_cents status created_by created_at "
        "evaluated_on"
    ),
}
