"""Par-based suggested orders and the stock counts behind them.

Suggestions top the site up to par: contract par (or a rule-line
par override) minus the latest stock count on or before the
placement date, rounded up to the pack multiple, capped at the
line maximum and lifted to the line minimum, with every adjustment
named on the row. An item with no count is suggested at full par
and flagged ``counted`` false -- never silently assumed stocked.
Counts are recorded by an account with order access at the site,
against contracted items only.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.portal_common import (
    ceil_div,
    create_row,
    fetch_coded,
    parse_moment_text,
    require_access,
    require_active_account,
    require_pieces,
    require_role,
    resolve_item,
    stamp,
)
from linenloop.portal_orders import contract_lines, contract_scope, latest_counts
from linenloop.portal_rules import line_bounds, resolve_rule


@mutation
def record_stock_count(
    db: Database,
    actor: str,
    code: str,
    account_code: str,
    contract_code: str,
    item_code: str,
    on_hand: int,
    counted_on: str,
) -> Row:
    """Record an on-hand count at the contract's site for suggestions."""
    account = require_active_account(db, account_code)
    require_role(account, "orderer", "recording stock counts")
    contract, site_id = contract_scope(db, account, contract_code)
    require_access(db, account, site_id, "order", "recording stock counts")
    item = resolve_item(db, item_code)
    if item_code not in contract_lines(db, int(contract["id"])):
        raise ValidationError(f"item {item_code} is not on contract {contract_code}")
    create_row(
        db,
        actor,
        "portal_stock_counts",
        "portal_stock_count",
        "portal stock count",
        {
            "code": v.require_code(code, "stock count code"),
            "account_id": int(account["id"]),
            "customer_id": int(account["customer_id"]),
            "site_id": site_id,
            "item_id": int(item["id"]),
            "on_hand": require_pieces(on_hand, "on hand", 0),
            "counted_on": v.parse_date(counted_on, "counted on").isoformat(),
            "created_at": stamp(),
        },
        {"code": code, "account": account_code, "item": item_code},
    )
    return fetch_coded(
        db,
        "SELECT x.*, a.code AS account_code, i.code AS item_code"
        " FROM portal_stock_counts x JOIN portal_accounts a ON a.id = x.account_id"
        " JOIN items i ON i.id = x.item_id",
        code,
        "portal stock count",
    )


def suggest_order(
    db: Database, account_code: str, contract_code: str, placed_at: str
) -> dict[str, object]:
    """Par-based suggested quantities for every contracted item."""
    account = require_active_account(db, account_code)
    require_role(account, "orderer", "suggested orders")
    contract, site_id = contract_scope(db, account, contract_code)
    require_access(db, account, site_id, "order", "suggested orders")
    placed_day, _placed_time = parse_moment_text(placed_at)
    rule = resolve_rule(db, int(account["customer_id"]), site_id, int(contract["id"]), placed_day)
    counts = latest_counts(db, int(account["customer_id"]), site_id, placed_day)
    rows: list[dict[str, object]] = []
    total_pieces = 0
    total_cents = 0
    for item_code, line in contract_lines(db, int(contract["id"])).items():
        low, high, pack, par_override = line_bounds(db, rule, int(line["item_id"]))
        par = par_override if par_override is not None else int(line["par_level"])
        count = counts.get(int(line["item_id"]))
        on_hand = int(count["on_hand"]) if count else None
        shortfall = max(0, par - (on_hand or 0))
        suggested = ceil_div(shortfall, pack) * pack if shortfall else 0
        adjustments: list[str] = []
        if suggested and suggested < low:
            suggested = ceil_div(low, pack) * pack
            adjustments.append("lifted_to_minimum")
        if suggested > high:
            suggested = (high // pack) * pack
            adjustments.append("capped_at_maximum")
        amount = suggested * int(line["rental_cents"])
        total_pieces += suggested
        total_cents += amount
        rows.append(
            {
                "item_code": item_code,
                "par_level": par,
                "on_hand": on_hand,
                "counted": count is not None,
                "counted_on": count["counted_on"] if count else None,
                "shortfall": shortfall,
                "suggested_qty": suggested,
                "unit_cents": int(line["rental_cents"]),
                "amount_cents": amount,
                "adjustments": ",".join(adjustments),
            }
        )
    return {
        "account": account_code,
        "contract_code": contract_code,
        "rule_code": rule["code"],
        "placed_at": placed_at,
        "lines": rows,
        "total_pieces": total_pieces,
        "total_cents": total_cents,
        "within_total_bounds": int(rule["min_total_pieces"])
        <= total_pieces
        <= int(rule["max_total_pieces"]),
    }
