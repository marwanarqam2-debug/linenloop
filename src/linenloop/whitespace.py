"""Upsell and cross-sell whitespace against peer customers.

A gap is a service category (item category on a contract line) that
peers buy and this customer does not -- or buys at a par level far
below the peer median. Peers are active customers of the same kind;
when fewer than three exist the segment falls back to all active
customers and says so, because a "peer median" of one hotel is an
anecdote. Estimated value prices the median peer par at the median
peer unit price (contract override, else catalogue -- the same
precedence pricing.resolve_rental_price applies, aggregated), times
the customer's delivery turns per month from their contract
weekdays. It is an estimate for prioritising conversations, labelled
with every input, never a quote.
"""

from __future__ import annotations

from typing import Any, cast

from linenloop import validation as v
from linenloop.customers import CUSTOMER_KINDS, get_customer
from linenloop.db import Database, Row
from linenloop.items import ITEM_CATEGORIES
from linenloop.success_common import median_int

MIN_PEERS = 3


def _segment(db: Database, customer: Row) -> tuple[list[Row], str]:
    peers = db.query(
        "SELECT id, code, kind FROM customers"
        " WHERE status = 'active' AND kind = ? AND id != ? ORDER BY code",
        (customer["kind"], customer["id"]),
    )
    if len(peers) >= MIN_PEERS:
        return peers, f"kind:{customer['kind']}"
    everyone = db.query(
        "SELECT id, code, kind FROM customers WHERE status = 'active' AND id != ? ORDER BY code",
        (customer["id"],),
    )
    return everyone, "all_active_customers"


def _category_holdings(db: Database, customer_ids: list[int]) -> dict[int, dict[str, Row]]:
    """Per customer, per category: total par and unit prices paid."""
    if not customer_ids:
        return {}
    marks = ", ".join("?" for _ in customer_ids)
    rows = db.query(
        "SELECT c.customer_id, i.category, SUM(cl.par_level) AS par_level,"  # noqa: S608
        " COALESCE(cl.rental_cents, i.rental_cents) AS unit_cents, cl.par_level AS line_par"
        " FROM contract_lines cl JOIN contracts c ON c.id = cl.contract_id"
        " JOIN items i ON i.id = cl.item_id"
        f" WHERE c.customer_id IN ({marks}) AND c.status IN ('active', 'paused')"
        " GROUP BY c.customer_id, i.category, cl.contract_id, cl.item_id",
        tuple(customer_ids),
    )
    holdings: dict[int, dict[str, dict[str, Any]]] = {}
    for row in rows:
        per_customer = holdings.setdefault(int(row["customer_id"]), {})
        entry = per_customer.setdefault(str(row["category"]), {"par_level": 0, "unit_prices": []})
        entry["par_level"] = int(entry["par_level"]) + int(row["line_par"])
        prices = cast("list[int]", entry["unit_prices"])
        prices.append(int(row["unit_cents"]))
    return holdings


def _turns_per_month(db: Database, customer_id: int) -> float:
    row = db.query_one(
        "SELECT delivery_weekdays FROM contracts WHERE customer_id = ?"
        " AND status = 'active' ORDER BY code LIMIT 1",
        (customer_id,),
    )
    if row is None:
        return 12.0
    days = len([day for day in str(row["delivery_weekdays"]).split(",") if day])
    return round(days * 52 / 12, 2)


def customer_gaps(
    db: Database, customer_code: str, min_adoption_bps: int = 3000, expansion_ratio_bps: int = 7500
) -> dict[str, Any]:
    """Service gaps and under-par expansions for one customer, valued."""
    v.require_int(min_adoption_bps, "minimum adoption bps", 0, 10000)
    v.require_int(expansion_ratio_bps, "expansion ratio bps", 1, 10000)
    customer = get_customer(db, customer_code)
    peers, basis = _segment(db, customer)
    peer_ids = [int(peer["id"]) for peer in peers]
    holdings = _category_holdings(db, [int(customer["id"]), *peer_ids])
    own = holdings.get(int(customer["id"]), {})
    turns = _turns_per_month(db, int(customer["id"]))
    gaps: list[Row] = []
    for category in ITEM_CATEGORIES:
        adopters = [
            holdings[pid][category] for pid in peer_ids if category in holdings.get(pid, {})
        ]
        if not peers or not adopters:
            continue
        adoption_bps = round(10000 * len(adopters) / len(peers))
        if adoption_bps < min_adoption_bps:
            continue
        median_par = median_int([int(entry["par_level"]) for entry in adopters]) or 0
        prices = [price for entry in adopters for price in entry["unit_prices"]]
        median_unit = median_int(prices) or 0
        own_par = int(own[category]["par_level"]) if category in own else 0
        if own_par == 0:
            kind, delta_par = "cross_sell", median_par
        elif own_par * 10000 < median_par * expansion_ratio_bps:
            kind, delta_par = "expansion", median_par - own_par
        else:
            continue
        gaps.append(
            {
                "category": category,
                "kind": kind,
                "peer_adoption_bps": adoption_bps,
                "peers_adopting": len(adopters),
                "peers": len(peers),
                "median_peer_par": median_par,
                "customer_par": own_par,
                "delta_par": delta_par,
                "median_unit_cents": median_unit,
                "turns_per_month": turns,
                "estimated_monthly_cents": round(delta_par * median_unit * turns),
                "estimated_annual_cents": round(delta_par * median_unit * turns * 12),
            }
        )
    gaps.sort(key=lambda row: -int(row["estimated_monthly_cents"]))
    return {
        "customer_code": customer_code,
        "customer_kind": customer["kind"],
        "segment_basis": basis,
        "peers": len(peers),
        "gaps": gaps,
        "total_estimated_monthly_cents": sum(int(gap["estimated_monthly_cents"]) for gap in gaps),
        "total_estimated_annual_cents": sum(int(gap["estimated_annual_cents"]) for gap in gaps),
    }


def whitespace_matrix(
    db: Database, kind: str | None = None, min_adoption_bps: int = 3000
) -> list[Row]:
    """Customers x categories: held, gap (with value), or not a gap."""
    if kind is not None:
        kind = v.require_choice(kind, CUSTOMER_KINDS, "customer kind")
    customers = db.query(
        "SELECT code FROM customers WHERE status = 'active'"
        " AND (? IS NULL OR kind = ?) ORDER BY code",
        (kind, kind),
    )
    matrix: list[Row] = []
    for customer in customers:
        result = customer_gaps(db, str(customer["code"]), min_adoption_bps)
        gap_by_category = {gap["category"]: gap for gap in result["gaps"]}
        held = {
            str(row["category"])
            for row in db.query(
                "SELECT DISTINCT i.category FROM contract_lines cl"
                " JOIN contracts c ON c.id = cl.contract_id"
                " JOIN items i ON i.id = cl.item_id JOIN customers cu ON cu.id = c.customer_id"
                " WHERE cu.code = ? AND c.status IN ('active', 'paused')",
                (customer["code"],),
            )
        }
        cells: dict[str, Any] = {}
        for category in ITEM_CATEGORIES:
            if category in gap_by_category:
                gap = gap_by_category[category]
                cells[category] = {
                    "state": gap["kind"],
                    "estimated_monthly_cents": gap["estimated_monthly_cents"],
                }
            elif category in held:
                cells[category] = {"state": "held", "estimated_monthly_cents": 0}
            else:
                cells[category] = {"state": "none", "estimated_monthly_cents": 0}
        matrix.append(
            {
                "customer_code": customer["code"],
                "segment_basis": result["segment_basis"],
                "cells": cells,
                "total_estimated_monthly_cents": result["total_estimated_monthly_cents"],
            }
        )
    return sorted(matrix, key=lambda row: -int(row["total_estimated_monthly_cents"]))


def top_opportunities(
    db: Database, kind: str | None = None, limit: int = 20, min_adoption_bps: int = 3000
) -> list[Row]:
    """Every customer's gaps flattened and ranked by estimated value."""
    v.require_int(limit, "limit", 1, 1000)
    if kind is not None:
        kind = v.require_choice(kind, CUSTOMER_KINDS, "customer kind")
    customers = db.query(
        "SELECT code FROM customers WHERE status = 'active'"
        " AND (? IS NULL OR kind = ?) ORDER BY code",
        (kind, kind),
    )
    opportunities: list[Row] = []
    for customer in customers:
        result = customer_gaps(db, str(customer["code"]), min_adoption_bps)
        for gap in result["gaps"]:
            opportunities.append({"customer_code": customer["code"], **gap})
    opportunities.sort(key=lambda row: -int(row["estimated_monthly_cents"]))
    return opportunities[:limit]


def category_adoption(db: Database, kind: str | None = None) -> list[Row]:
    """Adoption of every category across active customers of a kind."""
    if kind is not None:
        kind = v.require_choice(kind, CUSTOMER_KINDS, "customer kind")
    customers = db.query(
        "SELECT id, code FROM customers WHERE status = 'active'"
        " AND (? IS NULL OR kind = ?) ORDER BY code",
        (kind, kind),
    )
    holdings = _category_holdings(db, [int(row["id"]) for row in customers])
    rows: list[Row] = []
    for category in ITEM_CATEGORIES:
        adopters = [
            holdings[int(row["id"])][category]
            for row in customers
            if category in holdings.get(int(row["id"]), {})
        ]
        rows.append(
            {
                "category": category,
                "customers": len(customers),
                "adopting": len(adopters),
                "adoption_bps": round(10000 * len(adopters) / len(customers)) if customers else 0,
                "median_par": median_int([int(entry["par_level"]) for entry in adopters]),
            }
        )
    return sorted(rows, key=lambda row: -int(row["adoption_bps"]))
