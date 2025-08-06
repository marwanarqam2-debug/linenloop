"""Contract portfolio optimisation: margin against scarce capacity.

A snapshot freezes one period's contract economics -- revenue, cost
and committed pieces per contract, entered explicitly (the costing
rounds own where those numbers come from; this round owns comparing
them). Finalising reconciles totals to lines exactly, states margin
in bps floored via :func:`linenloop.tenders_common.margin_bps` so it
is never flattered, apportions capacity share in bps by largest
remainder so shares sum to 10000, and refuses commitments beyond
capacity. Each line earns a recommendation -- ``exit`` for negative
margin, ``renegotiate`` below target, ``renew`` for a healthy
contract ending inside the renewal window, ``review`` otherwise --
as advice with a stated reason, never an action.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.market_common import (
    audit,
    create_row,
    fetch_coded,
    insert_child_row,
    list_rows,
    require_cents,
    require_pieces,
    resolve_contract,
    resolve_plant,
    stamp,
)
from linenloop.tenders_common import allocate_exact, margin_bps

SNAPSHOT_STATUSES = ("draft", "finalised")

_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM market_portfolio_snapshots x"
    " LEFT JOIN plants p ON p.id = x.plant_id"
)
_LINE_SELECT = (
    "SELECT l.*, c.code AS contract_code, cu.code AS customer_code"
    " FROM market_portfolio_lines l"
    " JOIN contracts c ON c.id = l.contract_id"
    " JOIN customers cu ON cu.id = l.customer_id"
    " WHERE l.snapshot_id = ? ORDER BY l.margin_bps, c.code"
)


@mutation
def create_snapshot(
    db: Database,
    actor: str,
    code: str,
    as_of: str,
    period_start: str,
    period_end: str,
    capacity_pieces: int,
    target_margin_bps: int = 2000,
    renewal_window_days: int = 90,
    plant_code: str = "",
) -> Row:
    code = v.require_code(code, "portfolio snapshot code")
    day = v.parse_date(as_of, "as of date")
    start, end = v.parse_period(period_start, period_end)
    capacity = require_pieces(capacity_pieces, "capacity pieces", 1)
    target = v.require_strict_int(target_margin_bps, "target margin bps", -10000, 9999)
    window = v.require_strict_int(renewal_window_days, "renewal window days", 0, 3650)
    plant_id = int(resolve_plant(db, plant_code)["id"]) if plant_code else None
    create_row(
        db,
        actor,
        "market_portfolio_snapshots",
        "market_portfolio_snapshot",
        "portfolio snapshot",
        {
            "code": code,
            "as_of": day.isoformat(),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "plant_id": plant_id,
            "capacity_pieces": capacity,
            "target_margin_bps": target,
            "renewal_window_days": window,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_snapshot(db, code)


def snapshot_row(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "portfolio snapshot")


def snapshot_lines(db: Database, snapshot_id: int) -> list[Row]:
    return db.query(_LINE_SELECT, (snapshot_id,))


def get_snapshot(db: Database, code: str) -> Row:
    snapshot = snapshot_row(db, code)
    snapshot["lines"] = snapshot_lines(db, int(snapshot["id"]))
    return snapshot


def list_snapshots(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, SNAPSHOT_STATUSES)
    return list_rows(db, _SELECT, "x.as_of, x.code", limit, ("x.status", cleaned))


@mutation
def add_line(
    db: Database,
    actor: str,
    snapshot_code: str,
    contract_code: str,
    revenue_cents: int,
    cost_cents: int,
    committed_pieces: int,
) -> Row:
    snapshot = snapshot_row(db, snapshot_code)
    if snapshot["status"] != "draft":
        raise StateError(
            f"portfolio snapshot {snapshot_code} is {snapshot['status']}; lines need a draft"
        )
    revenue = require_cents(revenue_cents, "revenue cents", 1)
    cost = require_cents(cost_cents, "cost cents", 0)
    committed = require_pieces(committed_pieces, "committed pieces", 0)
    contract = resolve_contract(db, contract_code)
    if contract["status"] == "draft":
        raise StateError(f"contract {contract_code} is draft; portfolio lines need a live contract")
    existing = db.query_one(
        "SELECT id FROM market_portfolio_lines WHERE snapshot_id = ? AND contract_id = ?",
        (snapshot["id"], contract["id"]),
    )
    if existing:
        raise ConflictError(
            f"contract {contract_code} already has a line in snapshot {snapshot_code}"
        )
    insert_child_row(
        db,
        "market_portfolio_lines",
        {
            "snapshot_id": int(snapshot["id"]),
            "contract_id": int(contract["id"]),
            "customer_id": int(contract["customer_id"]),
            "revenue_cents": revenue,
            "cost_cents": cost,
            "margin_cents": revenue - cost,
            "margin_bps": margin_bps(revenue, cost),
            "committed_pieces": committed,
            "contract_ends_on": str(contract["ends_on"] or ""),
        },
    )
    audit(
        db,
        actor,
        "market_portfolio_snapshot.line",
        "market_portfolio_snapshot",
        int(snapshot["id"]),
        {"code": snapshot_code, "contract": contract_code},
    )
    return get_snapshot(db, snapshot_code)


def _recommendation(snapshot: Row, line: Row) -> tuple[str, str]:
    margin = int(line["margin_bps"])
    target = int(snapshot["target_margin_bps"])
    if margin < 0:
        return "exit", f"negative margin {margin} bps"
    if margin < target:
        return "renegotiate", f"margin {margin} bps below target {target} bps"
    ends = str(line["contract_ends_on"] or "")
    if ends:
        as_of = date.fromisoformat(str(snapshot["as_of"]))
        horizon = as_of + timedelta(days=int(snapshot["renewal_window_days"]))
        if date.fromisoformat(ends) <= horizon:
            return "renew", f"healthy margin {margin} bps, contract ends {ends}"
    return "review", f"healthy margin {margin} bps, no renewal due in window"


@mutation
def finalise_snapshot(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "finalise date")
    snapshot = snapshot_row(db, code)
    if snapshot["status"] != "draft":
        raise StateError(f"portfolio snapshot {code} is {snapshot['status']}, not draft")
    lines = snapshot_lines(db, int(snapshot["id"]))
    if not lines:
        raise StateError(f"portfolio snapshot {code} has no lines; add contracts first")
    committed = sum(int(line["committed_pieces"]) for line in lines)
    capacity = int(snapshot["capacity_pieces"])
    if committed > capacity:
        raise ConflictError(
            f"portfolio commits {committed} pieces against capacity {capacity};"
            " over-allocation refused"
        )
    revenue = sum(int(line["revenue_cents"]) for line in lines)
    cost = sum(int(line["cost_cents"]) for line in lines)
    drivers = [(str(line["contract_code"]), int(line["committed_pieces"])) for line in lines]
    shares = (
        allocate_exact(10000, drivers)
        if committed
        else dict.fromkeys([code for code, _ in drivers], 0)
    )
    for line in lines:
        recommendation, reason = _recommendation(snapshot, line)
        db.execute(
            "UPDATE market_portfolio_lines SET capacity_share_bps = ?,"
            " recommendation = ?, reason = ? WHERE id = ?",
            (shares[str(line["contract_code"])], recommendation, reason, line["id"]),
        )
    db.execute(
        "UPDATE market_portfolio_snapshots SET status = 'finalised', contract_count = ?,"
        " revenue_cents = ?, cost_cents = ?, margin_cents = ?, margin_bps = ?,"
        " committed_pieces = ?, utilisation_bps = ?, finalised_on = ? WHERE id = ?",
        (
            len(lines),
            revenue,
            cost,
            revenue - cost,
            margin_bps(revenue, cost),
            committed,
            ratio_bps(committed, capacity),
            day.isoformat(),
            snapshot["id"],
        ),
    )
    audit(
        db,
        actor,
        "market_portfolio_snapshot.finalise",
        "market_portfolio_snapshot",
        int(snapshot["id"]),
        {"code": code, "contracts": len(lines), "margin_cents": revenue - cost},
    )
    return get_snapshot(db, code)
