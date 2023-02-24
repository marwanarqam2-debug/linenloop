"""Territory rebalancing: suggested site moves that even the rounds.

Workload balance reporting says the rounds are uneven; this module
says what to do about it. It simulates moving sites from the busiest
active territory to the quietest, choosing at each step the site
whose recent delivery count best closes the gap without overshooting
it, and breaking ties toward the site nearest the receiving
territory's centroid so the cure does not create absurd geography.

Suggestions are a report, not an action: applying them is a separate
explicit call, because moving a site between rounds changes driver
familiarity and customer expectations in ways a delivery count does
not capture. Sites without coordinates can still be suggested (the
distance tie-break simply cannot favour them), and a move is only
suggested while it strictly reduces the spread.
"""

from __future__ import annotations

from typing import Any

from linenloop import geo, territories
from linenloop import validation as v
from linenloop.db import Database, mutation


def _site_workloads(db: Database, start: str, end: str) -> list[dict[str, Any]]:
    """Assigned sites with their delivery count in the window."""
    return db.query(
        "SELECT t.code AS territory_code, cu.code AS customer_code,"
        " s.code AS site_code, s.latitude, s.longitude,"
        " COUNT(DISTINCT d.id) AS deliveries"
        " FROM territory_sites ts"
        " JOIN territories t ON t.id = ts.territory_id AND t.status = 'active'"
        " JOIN customer_sites s ON s.id = ts.site_id"
        " JOIN customers cu ON cu.id = s.customer_id"
        " LEFT JOIN contracts c ON c.site_id = s.id"
        " LEFT JOIN deliveries d ON d.contract_id = c.id"
        "   AND d.scheduled_on BETWEEN ? AND ? AND d.status <> 'cancelled'"
        " GROUP BY ts.site_id ORDER BY t.code, cu.code, s.code",
        (start, end),
    )


def _centroids(sites: list[dict[str, Any]]) -> dict[str, geo.Point | None]:
    """Mean coordinate per territory, or None when nothing is placed."""
    points: dict[str, list[geo.Point]] = {}
    for site in sites:
        if site["latitude"] is not None and site["longitude"] is not None:
            points.setdefault(str(site["territory_code"]), []).append(
                (float(site["latitude"]), float(site["longitude"]))
            )
    return {
        code: (
            sum(point[0] for point in placed) / len(placed),
            sum(point[1] for point in placed) / len(placed),
        )
        if placed
        else None
        for code, placed in points.items()
    }


def _distance_to(site: dict[str, Any], centroid: geo.Point | None) -> int | None:
    if centroid is None or site["latitude"] is None or site["longitude"] is None:
        return None
    return geo.haversine_km_milli(
        float(site["latitude"]), float(site["longitude"]), centroid[0], centroid[1]
    )


def _spread(loads: dict[str, int]) -> int:
    return max(loads.values()) - min(loads.values()) if loads else 0


def suggest_rebalance(db: Database, as_of: str, max_moves: int = 10) -> dict[str, Any]:
    """Greedy site moves that strictly reduce the workload spread.

    Each step takes the busiest and quietest territories, then the
    busiest territory's site whose delivery count is closest to half
    the gap (moving it swaps the two loads toward each other), with
    distance to the receiver's centroid as tie-break. The simulation
    stops when no single move reduces the spread, when the spread
    reaches zero, or at ``max_moves``.
    """
    v.require_int(max_moves, "max moves", 1, 100)
    balance = territories.workload_balance(db, as_of)
    loads = {str(row["territory_code"]): int(row["deliveries"]) for row in balance["territories"]}
    sites = _site_workloads(db, str(balance["window_start"]), str(balance["window_end"]))
    centroids = _centroids(sites)
    owner = {
        (str(site["customer_code"]), str(site["site_code"])): str(site["territory_code"])
        for site in sites
    }
    moves: list[dict[str, Any]] = []
    while loads and _spread(loads) > 0 and len(moves) < max_moves:
        busiest = max(loads, key=lambda code: (loads[code], code))
        quietest = min(loads, key=lambda code: (loads[code], code))
        if busiest == quietest:
            break
        gap = loads[busiest] - loads[quietest]
        candidates = [
            site
            for site in sites
            if owner[(str(site["customer_code"]), str(site["site_code"]))] == busiest
            and 0 < int(site["deliveries"]) < gap
        ]
        if not candidates:
            break

        def rank(
            site: dict[str, Any], gap: int = gap, quietest: str = quietest
        ) -> tuple[int, int, str, str]:
            distance = _distance_to(site, centroids.get(quietest))
            return (
                abs(gap - 2 * int(site["deliveries"])),
                distance if distance is not None else 10**12,
                str(site["customer_code"]),
                str(site["site_code"]),
            )

        chosen = min(candidates, key=rank)
        deliveries = int(chosen["deliveries"])
        before = _spread(loads)
        loads[busiest] -= deliveries
        loads[quietest] += deliveries
        if _spread(loads) >= before:
            loads[busiest] += deliveries
            loads[quietest] -= deliveries
            break
        owner[(str(chosen["customer_code"]), str(chosen["site_code"]))] = quietest
        moves.append(
            {
                "customer_code": chosen["customer_code"],
                "site_code": chosen["site_code"],
                "from_territory": busiest,
                "to_territory": quietest,
                "deliveries": deliveries,
                "distance_to_receiver_km_milli": _distance_to(chosen, centroids.get(quietest)),
                "spread_after": _spread(loads),
            }
        )
    return {
        "as_of": balance["as_of"],
        "window_start": balance["window_start"],
        "window_end": balance["window_end"],
        "imbalance_bps": balance["imbalance_bps"],
        "spread_before": _spread(
            {str(row["territory_code"]): int(row["deliveries"]) for row in balance["territories"]}
        ),
        "spread_after": _spread(loads),
        "loads_after": dict(sorted(loads.items())),
        "moves": moves,
    }


@mutation
def apply_rebalance(db: Database, actor: str, as_of: str, max_moves: int = 10) -> dict[str, Any]:
    """Apply the suggested moves, returning the plan that was applied.

    The plan is recomputed inside the transaction so what is applied
    is what the current data suggests, never a stale report. Each
    move unassigns then assigns, which keeps the exclusive-assignment
    invariant and writes the usual audit entries for both halves.
    """
    plan = suggest_rebalance(db, as_of, max_moves)
    for move in plan["moves"]:
        territories.unassign_site(
            db,
            actor,
            str(move["from_territory"]),
            str(move["customer_code"]),
            str(move["site_code"]),
        )
        territories.assign_site(
            db,
            actor,
            str(move["to_territory"]),
            str(move["customer_code"]),
            str(move["site_code"]),
        )
    return {**plan, "applied": len(plan["moves"])}
