"""Flow readiness digest: what an operations lead asks daily.

``ready`` is false exactly when a TOC step is overdue, an adopted
plan peaks at or above 95%, or an open constraint sits at
saturation. Dates are explicit; nothing reads the clock.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.flow_bottlenecks import latest_constraint
from linenloop.flow_networks import get_network
from linenloop.records import sum_query

ADOPTED_PEAK_ALERT_BPS = 9500


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def flow_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date")
    overdue_steps = _count(
        db,
        "SELECT COUNT(*) AS n FROM flow_toc_steps s"
        " JOIN flow_toc_cycles c ON c.id = s.cycle_id"
        " WHERE c.status = 'open' AND s.status = 'pending' AND s.due_on < ?",
        (day.isoformat(),),
    )
    hot_adopted = _count(
        db,
        "SELECT COUNT(*) AS n FROM flow_plans WHERE status = 'adopted'"
        " AND peak_utilisation_bps >= ?",
        (ADOPTED_PEAK_ALERT_BPS,),
    )
    saturated = _count(
        db,
        "SELECT COUNT(*) AS n FROM flow_constraint_history"
        " WHERE relieved_on = '' AND utilisation_bps >= 10000",
    )
    constraints: list[Row] = []
    for network in db.query(
        "SELECT id, code FROM flow_networks WHERE status = 'active' ORDER BY code"
    ):
        latest = latest_constraint(db, int(network["id"]))
        if latest is not None:
            constraints.append(
                {
                    "network_code": network["code"],
                    "constraint_code": latest["constraint_code"],
                    "constraint_utilisation_bps": int(latest["constraint_utilisation_bps"]),
                    "analysed_on": latest["analysed_on"],
                }
            )
    return {
        "as_of": day.isoformat(),
        "active_networks": _count(
            db, "SELECT COUNT(*) AS n FROM flow_networks WHERE status = 'active'"
        ),
        "active_nodes": _count(db, "SELECT COUNT(*) AS n FROM flow_nodes WHERE status = 'active'"),
        "maintenance_nodes": _count(
            db, "SELECT COUNT(*) AS n FROM flow_nodes WHERE status = 'maintenance'"
        ),
        "active_profiles": _count(
            db, "SELECT COUNT(*) AS n FROM flow_demand_profiles WHERE status = 'active'"
        ),
        "draft_plans": _count(db, "SELECT COUNT(*) AS n FROM flow_plans WHERE status = 'draft'"),
        "adopted_plans": _count(
            db, "SELECT COUNT(*) AS n FROM flow_plans WHERE status = 'adopted'"
        ),
        "draft_unallocated_grams": sum_query(
            db,
            "SELECT COALESCE(SUM(total_unallocated_grams), 0) AS total"
            " FROM flow_plans WHERE status = 'draft'",
            (),
        ),
        "open_toc_cycles": _count(
            db, "SELECT COUNT(*) AS n FROM flow_toc_cycles WHERE status = 'open'"
        ),
        "overdue_toc_steps": overdue_steps,
        "active_dbr_policies": _count(
            db, "SELECT COUNT(*) AS n FROM flow_dbr_policies WHERE status = 'active'"
        ),
        "evaluated_scenarios": _count(
            db, "SELECT COUNT(*) AS n FROM flow_scenarios WHERE status = 'evaluated'"
        ),
        "finalised_throughput_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(throughput_cents), 0) AS total"
            " FROM flow_throughput_periods WHERE status = 'finalised'",
            (),
        ),
        "constraints": constraints,
        "ready": overdue_steps == 0 and hot_adopted == 0 and saturated == 0,
    }


def network_report(db: Database, network: str) -> Row:
    """One network's nodes, adopted plan, constraint and TOC state."""
    parent = get_network(db, network)
    network_id = int(parent["id"])
    latest = latest_constraint(db, network_id)
    adopted = db.query(
        "SELECT code, profile_id, peak_utilisation_bps, total_transport_cents"
        " FROM flow_plans WHERE network_id = ? AND status = 'adopted' ORDER BY code",
        (network_id,),
    )
    return {
        "network_code": network,
        "status": parent["status"],
        "nodes": db.query(
            "SELECT code, node_kind, status, capacity_grams_per_hour,"
            " capacity_pieces_per_hour FROM flow_nodes"
            " WHERE network_id = ? ORDER BY code",
            (network_id,),
        ),
        "link_count": _count(
            db, "SELECT COUNT(*) AS n FROM flow_links WHERE network_id = ?", (network_id,)
        ),
        "adopted_plans": adopted,
        "latest_constraint": (
            {
                "constraint_code": latest["constraint_code"],
                "constraint_utilisation_bps": int(latest["constraint_utilisation_bps"]),
                "analysed_on": latest["analysed_on"],
            }
            if latest is not None
            else None
        ),
        "open_toc_cycles": _count(
            db,
            "SELECT COUNT(*) AS n FROM flow_toc_cycles WHERE network_id = ? AND status = 'open'",
            (network_id,),
        ),
        "open_constraints": _count(
            db,
            "SELECT COUNT(*) AS n FROM flow_constraint_history"
            " WHERE network_id = ? AND relieved_on = ''",
            (network_id,),
        ),
    }
