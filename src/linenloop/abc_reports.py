"""ABC profitability against the simple margin it corrects.

:mod:`linenloop.profitability` reports contribution after directly
attributable costs and deliberately leaves plant overhead unallocated.
This report completes the picture: allocations from pools whose period
falls inside the reporting window are charged to customers (contract
allocations roll up to the contract's customer), giving an ABC profit
and margin beside the simple contribution, with the rank movement
between the two views. Customers who look profitable simply because
overhead was never charged to them are exactly who this surfaces.
Pool reconciliation for the window is reported alongside, so a reader
can see every allocated cent came from a stated pool total.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.profitability import customer_profitability
from linenloop.tenders_common import margin_bps


def _allocations_by_customer(db: Database, start: str, end: str) -> dict[str, Row]:
    rows = db.query(
        "SELECT cu.code AS customer_code, p.code AS pool_code, p.driver_kind,"
        " SUM(a.allocated_cents) AS allocated FROM abc_allocations a"
        " JOIN abc_cost_pools p ON p.id = a.pool_id"
        " LEFT JOIN contracts c ON c.id = a.contract_id"
        " JOIN customers cu ON cu.id = COALESCE(a.customer_id, c.customer_id)"
        " WHERE p.period_start >= ? AND p.period_end <= ?"
        " GROUP BY cu.code, p.code, p.driver_kind ORDER BY cu.code, p.code",
        (start, end),
    )
    by_customer: dict[str, Row] = {}
    for row in rows:
        entry = by_customer.setdefault(
            str(row["customer_code"]), {"allocated_cents": 0, "pools": []}
        )
        entry["allocated_cents"] += int(row["allocated"])
        entry["pools"].append(
            {
                "pool_code": row["pool_code"],
                "driver_kind": row["driver_kind"],
                "allocated_cents": int(row["allocated"]),
            }
        )
    return by_customer


def abc_profitability(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Simple contribution vs ABC profit per customer, rank movement shown."""
    start, end = v.parse_period(period_start, period_end)
    simple = customer_profitability(db, start.isoformat(), end.isoformat())
    allocated = _allocations_by_customer(db, start.isoformat(), end.isoformat())
    rows: list[Row] = []
    seen: set[str] = set()
    for entry in simple:
        code = str(entry["customer_code"])
        seen.add(code)
        charge = allocated.get(code, {"allocated_cents": 0, "pools": []})
        revenue = int(entry["net_revenue_cents"])
        contribution = int(entry["contribution_cents"])
        abc_profit = contribution - int(charge["allocated_cents"])
        rows.append(
            {
                "customer_code": code,
                "customer_name": entry["customer_name"],
                "net_revenue_cents": revenue,
                "simple_contribution_cents": contribution,
                "simple_margin_bps": margin_bps(revenue, revenue - contribution)
                if revenue > 0
                else None,
                "abc_allocated_cents": int(charge["allocated_cents"]),
                "abc_profit_cents": abc_profit,
                "abc_margin_bps": margin_bps(revenue, revenue - abc_profit)
                if revenue > 0
                else None,
                "pools": charge["pools"],
            }
        )
    # Allocated customers with no invoiced revenue still carry cost;
    # omitting them would hide exactly the loss ABC exists to show.
    for code in sorted(set(allocated) - seen):
        charge = allocated[code]
        rows.append(
            {
                "customer_code": code,
                "customer_name": code,
                "net_revenue_cents": 0,
                "simple_contribution_cents": 0,
                "simple_margin_bps": None,
                "abc_allocated_cents": int(charge["allocated_cents"]),
                "abc_profit_cents": -int(charge["allocated_cents"]),
                "abc_margin_bps": None,
                "pools": charge["pools"],
            }
        )
    simple_rank = {
        row["customer_code"]: rank
        for rank, row in enumerate(
            sorted(rows, key=lambda r: -int(r["simple_contribution_cents"])), start=1
        )
    }
    abc_rank = {
        row["customer_code"]: rank
        for rank, row in enumerate(sorted(rows, key=lambda r: -int(r["abc_profit_cents"])), start=1)
    }
    for row in rows:
        row["simple_rank"] = simple_rank[row["customer_code"]]
        row["abc_rank"] = abc_rank[row["customer_code"]]
        row["rank_movement"] = simple_rank[row["customer_code"]] - abc_rank[row["customer_code"]]
        row["overhead_share_bps"] = (
            int(row["abc_allocated_cents"]) * 10000 // int(row["net_revenue_cents"])
            if row["net_revenue_cents"]
            else None
        )
    return sorted(rows, key=lambda r: -int(r["abc_profit_cents"]))


def abc_reconciliation(db: Database, period_start: str, period_end: str) -> Row:
    """Every pool in the window: total, allocated, difference."""
    start, end = v.parse_period(period_start, period_end)
    pools = db.query(
        "SELECT p.code, p.driver_kind, p.status, p.total_cents,"
        " COALESCE(SUM(a.allocated_cents), 0) AS allocated_cents"
        " FROM abc_cost_pools p LEFT JOIN abc_allocations a ON a.pool_id = p.id"
        " WHERE p.period_start >= ? AND p.period_end <= ?"
        " GROUP BY p.id ORDER BY p.code",
        (start.isoformat(), end.isoformat()),
    )
    for pool in pools:
        pool["difference_cents"] = int(pool["total_cents"]) - int(pool["allocated_cents"])
    total = sum(int(pool["total_cents"]) for pool in pools)
    allocated_total = sum(int(pool["allocated_cents"]) for pool in pools)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "pools": pools,
        "total_pool_cents": total,
        "total_allocated_cents": allocated_total,
        "difference_cents": total - allocated_total,
        "all_reconciled": all(pool["difference_cents"] == 0 for pool in pools),
    }


def contract_abc_profitability(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Allocated cost per contract, for contract-level review.

    Revenue is not stated per contract in the invoice schema (invoices
    are per customer), so this reports the cost side honestly rather
    than splitting customer revenue by an invented rule.
    """
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT c.code AS contract_code, cu.code AS customer_code,"
        " SUM(a.allocated_cents) AS abc_allocated_cents,"
        " COUNT(DISTINCT a.pool_id) AS pools FROM abc_allocations a"
        " JOIN abc_cost_pools p ON p.id = a.pool_id"
        " JOIN contracts c ON c.id = a.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " WHERE p.period_start >= ? AND p.period_end <= ?"
        " GROUP BY c.code, cu.code ORDER BY abc_allocated_cents DESC, c.code",
        (start.isoformat(), end.isoformat()),
    )


def abc_summary(db: Database, period_start: str, period_end: str) -> Row:
    """Headline ABC position: pools, reconciliation, loss-makers."""
    rows = abc_profitability(db, period_start, period_end)
    reconciliation = abc_reconciliation(db, period_start, period_end)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "customers": len(rows),
        "total_pool_cents": reconciliation["total_pool_cents"],
        "all_reconciled": reconciliation["all_reconciled"],
        "abc_loss_makers": [
            row["customer_code"] for row in rows if int(row["abc_profit_cents"]) < 0
        ],
        "simple_profitable_abc_loss": [
            row["customer_code"]
            for row in rows
            if int(row["simple_contribution_cents"]) > 0 and int(row["abc_profit_cents"]) < 0
        ],
    }
