"""Liquidity forecast: the cash-flow forecast opened from real cash.

Split from :mod:`linenloop.treasury` at the reporting seam: accounts
and movements live there, the forecast that consumes their position
(and the existing receivables/payables forecast) lives here.
"""

from __future__ import annotations

from typing import Any

from linenloop import cashflow
from linenloop import validation as v
from linenloop.db import Database
from linenloop.finance2_common import require_cents
from linenloop.treasury import cash_position


def liquidity_forecast(
    db: Database,
    as_of: str,
    horizon_weeks: int,
    reserve_cents: int,
    include_deposits: bool = False,
) -> dict[str, Any]:
    """Cash-flow forecast opened from the real USD cash position.

    Pending transfers between two USD accounts net to zero and are
    ignored; a pending transfer crossing out of USD leaves in its
    value week (and the reverse arrives), because that cash really
    does leave the USD position. Weeks closing below the stated
    reserve are named, not hidden inside a total.
    """
    day = v.parse_date(as_of, "as-of date")
    reserve = require_cents(reserve_cents, "reserve")
    position = cash_position(db, as_of)
    opening = int(position["totals_by_currency_cents"].get("USD", 0))
    lines = cashflow.forecast_lines(db, as_of, horizon_weeks, opening, include_deposits)
    # Pending transfers are same-currency by construction, so they
    # net to zero in the total position; they still matter per
    # account, so they are listed rather than folded away.
    pending = db.query(
        "SELECT bt.code, bt.amount_cents, bt.value_on,"
        " fa.code AS from_account_code, ta.code AS to_account_code,"
        " fa.currency_code AS currency_code FROM bank_transfers bt"
        " JOIN bank_accounts fa ON fa.id = bt.from_account_id"
        " JOIN bank_accounts ta ON ta.id = bt.to_account_id"
        " WHERE bt.status = 'pending' ORDER BY bt.value_on, bt.code"
    )
    for line in lines:
        line["below_reserve"] = int(line["closing_cents"]) < reserve
    closings = [int(line["closing_cents"]) for line in lines]
    return {
        "as_of": day.isoformat(),
        "opening_usd_cents": opening,
        "reserve_cents": reserve,
        "non_usd_totals_cents": {
            code: total
            for code, total in position["totals_by_currency_cents"].items()
            if code != "USD"
        },
        "weeks": lines,
        "lowest_closing_cents": min(closings) if closings else opening,
        "shortfall_cents": max(0, reserve - (min(closings) if closings else opening)),
        "weeks_below_reserve": [str(line["week_start"]) for line in lines if line["below_reserve"]],
        "pending_transfers": pending,
    }
