"""Portfolio scenarios: what a price, volume or cost move would do.

A scenario applies three basis-point deltas -- price, volume and
unit cost -- to a finalised snapshot's lines, optionally dropping
contracts below a margin threshold (the exit leg of an
optimisation). Projected revenue per line is
``revenue * (1 + price) * (1 + volume)`` and projected cost
``cost * (1 + cost) * (1 + volume)``, each rounded once, half
away from zero, then summed exactly. Volume moves both sides,
price only revenue, cost only cost; nothing here estimates demand
response -- elasticity owns that, and a scenario that wants it
feeds the volume delta in explicitly.

Scenarios evaluate once, from draft, against the snapshot they
were created on, so a comparison is two frozen answers to the same
question. Comparing scenarios from different snapshots refuses:
their deltas would not share a base.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.market_common import (
    audit,
    create_row,
    fetch_coded,
    list_rows,
    round_div,
    stamp,
)
from linenloop.market_portfolio import get_snapshot, snapshot_lines
from linenloop.tenders_common import margin_bps

SCENARIO_STATUSES = ("draft", "evaluated")

_SELECT = (
    "SELECT x.*, s.code AS snapshot_code FROM market_scenarios x"
    " JOIN market_portfolio_snapshots s ON s.id = x.snapshot_id"
)


def _delta(value: int, field: str) -> int:
    return v.require_strict_int(value, field, -9000, 20000)


@mutation
def create_scenario(
    db: Database,
    actor: str,
    code: str,
    snapshot_code: str,
    name: str,
    price_delta_bps: int = 0,
    volume_delta_bps: int = 0,
    cost_delta_bps: int = 0,
    drop_below_margin_bps: int | None = None,
) -> Row:
    code = v.require_code(code, "scenario code")
    snapshot = get_snapshot(db, snapshot_code)
    if snapshot["status"] != "finalised":
        raise StateError(
            f"portfolio snapshot {snapshot_code} is {snapshot['status']};"
            " scenarios need a finalised snapshot"
        )
    drop = (
        v.require_strict_int(drop_below_margin_bps, "drop below margin bps", -10000, 9999)
        if drop_below_margin_bps is not None
        else None
    )
    create_row(
        db,
        actor,
        "market_scenarios",
        "market_scenario",
        "portfolio scenario",
        {
            "code": code,
            "snapshot_id": int(snapshot["id"]),
            "name": v.require_text(name, "name"),
            "price_delta_bps": _delta(price_delta_bps, "price delta bps"),
            "volume_delta_bps": _delta(volume_delta_bps, "volume delta bps"),
            "cost_delta_bps": _delta(cost_delta_bps, "cost delta bps"),
            "drop_below_margin_bps": drop,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_scenario(db, code)


def get_scenario(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "portfolio scenario")


def list_scenarios(db: Database, snapshot_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(db, _SELECT, "x.code", limit, ("s.code", snapshot_code or None))


@mutation
def evaluate_scenario(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "evaluation date")
    scenario = get_scenario(db, code)
    if scenario["status"] != "draft":
        raise StateError(f"portfolio scenario {code} is {scenario['status']}, not draft")
    snapshot = get_snapshot(db, str(scenario["snapshot_code"]))
    lines = snapshot_lines(db, int(snapshot["id"]))
    drop = scenario["drop_below_margin_bps"]
    kept = [line for line in lines if drop is None or int(line["margin_bps"]) >= int(drop)]
    price_factor = 10000 + int(scenario["price_delta_bps"])
    volume_factor = 10000 + int(scenario["volume_delta_bps"])
    cost_factor = 10000 + int(scenario["cost_delta_bps"])
    revenue = sum(
        round_div(int(line["revenue_cents"]) * price_factor * volume_factor, 100_000_000)
        for line in kept
    )
    cost = sum(
        round_div(int(line["cost_cents"]) * cost_factor * volume_factor, 100_000_000)
        for line in kept
    )
    margin = revenue - cost
    db.execute(
        "UPDATE market_scenarios SET status = 'evaluated', kept_contracts = ?,"
        " dropped_contracts = ?, projected_revenue_cents = ?,"
        " projected_cost_cents = ?, projected_margin_cents = ?,"
        " projected_margin_bps = ?, delta_margin_cents = ?, evaluated_on = ?"
        " WHERE id = ?",
        (
            len(kept),
            len(lines) - len(kept),
            revenue,
            cost,
            margin,
            margin_bps(revenue, cost) if revenue > 0 else 0,
            margin - int(snapshot["margin_cents"]),
            day.isoformat(),
            scenario["id"],
        ),
    )
    audit(
        db,
        actor,
        "market_scenario.evaluate",
        "market_scenario",
        int(scenario["id"]),
        {"code": code, "projected_margin_cents": margin, "kept": len(kept)},
    )
    return get_scenario(db, code)


def compare_scenarios(db: Database, code: str, other_code: str) -> Row:
    """Two evaluated scenarios on one snapshot, winner by margin."""
    first = get_scenario(db, code)
    second = get_scenario(db, other_code)
    for scenario in (first, second):
        if scenario["status"] != "evaluated":
            raise StateError(
                f"portfolio scenario {scenario['code']} is {scenario['status']};"
                " evaluate it before comparing"
            )
    if first["snapshot_id"] != second["snapshot_id"]:
        raise ConflictError(
            f"scenarios {code} and {other_code} sit on different snapshots"
            f" ({first['snapshot_code']} and {second['snapshot_code']});"
            " their deltas share no base"
        )
    margin_delta = int(second["projected_margin_cents"]) - int(first["projected_margin_cents"])
    winner = other_code if margin_delta > 0 else code if margin_delta < 0 else ""
    return {
        "snapshot_code": first["snapshot_code"],
        "code": code,
        "other_code": other_code,
        "projected_margin_cents": int(first["projected_margin_cents"]),
        "other_projected_margin_cents": int(second["projected_margin_cents"]),
        "margin_delta_cents": margin_delta,
        "projected_margin_bps": int(first["projected_margin_bps"]),
        "other_projected_margin_bps": int(second["projected_margin_bps"]),
        "revenue_delta_cents": int(second["projected_revenue_cents"])
        - int(first["projected_revenue_cents"]),
        "kept_contracts": int(first["kept_contracts"]),
        "other_kept_contracts": int(second["kept_contracts"]),
        "winner_code": winner,
    }
