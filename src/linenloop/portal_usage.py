"""Usage dashboard data, reconciling to deliveries.

Usage reads completed deliveries only -- planned or cancelled work
is not usage -- inside an inclusive period, for one customer and
optionally one site. The dashboard aggregates the same delivery
lines three ways, by site, by item and by month, and states
whether the three agree with each other and with the headline
totals; a snapshot stores those aggregates immutably under a code
so a customer can be shown the exact figures later. Values price
delivered pieces at the contract rental price (override first),
the same basis portal orders are valued on, in exact cents.

Shortage is planned minus delivered on deliver lines, never
negative per line in the source data; collected pieces are the
soiled return flow and are reported beside, never netted against,
deliveries.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.portal_common import (
    create_row,
    customer_row,
    fetch_coded,
    insert_child_row,
    list_rows,
    ratio_bps,
    resolve_site,
    stamp,
)

_SELECT = (
    "SELECT x.*, cu.code AS customer_code, s.code AS site_code"
    " FROM portal_usage_snapshots x JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN customer_sites s ON s.id = x.site_id"
)

# One aggregate shape for every dimension: delivery-line sums over
# completed deliveries. The dimension expression is a code literal
# from the table below, never user input; values stay bound.
_DIMENSIONS: dict[str, str] = {
    "site": "COALESCE(s.code, '')",
    "item": "i.code",
    "month": "substr(d.scheduled_on, 1, 7)",
}

_AGGREGATE = (
    "SELECT {key} AS dimension_key, COUNT(DISTINCT d.id) AS deliveries,"
    " SUM(CASE WHEN dl.kind = 'deliver' THEN dl.quantity_planned ELSE 0 END)"
    " AS planned_pieces,"
    " SUM(CASE WHEN dl.kind = 'deliver'"
    " THEN COALESCE(dl.quantity_actual, 0) ELSE 0 END) AS delivered_pieces,"
    " SUM(CASE WHEN dl.kind = 'collect'"
    " THEN COALESCE(dl.quantity_actual, 0) ELSE 0 END) AS collected_pieces,"
    " SUM(CASE WHEN dl.kind = 'deliver'"
    " THEN dl.quantity_planned - COALESCE(dl.quantity_actual, 0) ELSE 0 END)"
    " AS shortage_pieces,"
    " SUM(CASE WHEN dl.kind = 'deliver'"
    " THEN COALESCE(dl.quantity_actual, 0)"
    " * COALESCE(cl.rental_cents, i.rental_cents) ELSE 0 END) AS value_cents"
    " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
    " LEFT JOIN customer_sites s ON s.id = c.site_id"
    " JOIN delivery_lines dl ON dl.delivery_id = d.id"
    " JOIN items i ON i.id = dl.item_id"
    " LEFT JOIN contract_lines cl ON cl.contract_id = c.id AND cl.item_id = dl.item_id"
    " WHERE d.status = 'delivered' AND c.customer_id = ?"
    " AND d.scheduled_on BETWEEN ? AND ?"
    " AND (? IS NULL OR c.site_id = ?)"
)


def _scope(db: Database, customer_code: str, site_code: str) -> tuple[Row, int | None]:
    customer = customer_row(db, customer_code)
    site_id = int(resolve_site(db, customer_code, site_code)["id"]) if site_code else None
    return customer, site_id


def _aggregate(
    db: Database,
    customer_id: int,
    site_id: int | None,
    start: str,
    end: str,
    dimension: str,
) -> list[Row]:
    key = _DIMENSIONS[dimension]
    sql = _AGGREGATE.format(key=key) + f" GROUP BY {key} ORDER BY {key}"
    return db.query(sql, (customer_id, start, end, site_id, site_id))


def _totals(rows: list[Row]) -> dict[str, int]:
    fields = (
        "planned_pieces",
        "delivered_pieces",
        "collected_pieces",
        "shortage_pieces",
        "value_cents",
    )
    return {field: sum(int(row[field]) for row in rows) for field in fields}


def usage_dashboard(
    db: Database,
    customer_code: str,
    period_start: str,
    period_end: str,
    site_code: str = "",
) -> dict[str, Any]:
    """Live usage aggregates by site, item and month, with reconciliation."""
    start, end = v.parse_period(period_start, period_end)
    customer, site_id = _scope(db, customer_code, site_code)
    by_dimension = {
        dimension: _aggregate(
            db, int(customer["id"]), site_id, start.isoformat(), end.isoformat(), dimension
        )
        for dimension in _DIMENSIONS
    }
    totals = _totals(by_dimension["item"])
    deliveries_row = db.query_one(
        "SELECT COUNT(*) AS n FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " WHERE d.status = 'delivered' AND c.customer_id = ?"
        " AND d.scheduled_on BETWEEN ? AND ? AND (? IS NULL OR c.site_id = ?)",
        (customer["id"], start.isoformat(), end.isoformat(), site_id, site_id),
    )
    reconciled = all(_totals(rows) == totals for rows in by_dimension.values())
    return {
        "customer_code": customer_code,
        "site_code": site_code or None,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "deliveries": int(deliveries_row["n"]) if deliveries_row else 0,
        **totals,
        "fill_rate_bps": (
            ratio_bps(totals["delivered_pieces"], totals["planned_pieces"])
            if totals["planned_pieces"]
            else None
        ),
        "reconciled": reconciled,
        "by_site": by_dimension["site"],
        "by_item": by_dimension["item"],
        "by_month": by_dimension["month"],
    }


@mutation
def snapshot_usage(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    period_start: str,
    period_end: str,
    site_code: str = "",
) -> dict[str, object]:
    """Store the dashboard aggregates immutably under a code.

    One snapshot per customer, site scope and period: re-running a
    period is a conflict, not an overwrite, because a customer may
    already have been shown the first figures.
    """
    dashboard = usage_dashboard(db, customer_code, period_start, period_end, site_code)
    customer, site_id = _scope(db, customer_code, site_code)
    existing = db.query_one(
        "SELECT code FROM portal_usage_snapshots WHERE customer_id = ?"
        " AND site_id IS ? AND period_start = ? AND period_end = ?",
        (customer["id"], site_id, dashboard["period_start"], dashboard["period_end"]),
    )
    if existing:
        raise ConflictError(
            f"usage snapshot {existing['code']} already covers this scope and period"
        )
    snapshot_id = create_row(
        db,
        actor,
        "portal_usage_snapshots",
        "portal_usage_snapshot",
        "portal usage snapshot",
        {
            "code": v.require_code(code, "usage snapshot code"),
            "customer_id": int(customer["id"]),
            "site_id": site_id,
            "period_start": dashboard["period_start"],
            "period_end": dashboard["period_end"],
            "deliveries": dashboard["deliveries"],
            "planned_pieces": dashboard["planned_pieces"],
            "delivered_pieces": dashboard["delivered_pieces"],
            "collected_pieces": dashboard["collected_pieces"],
            "shortage_pieces": dashboard["shortage_pieces"],
            "value_cents": dashboard["value_cents"],
            "reconciled": 1 if dashboard["reconciled"] else 0,
            "generated_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "customer": customer_code},
    )
    for dimension, rows_key in (
        ("site", "by_site"),
        ("item", "by_item"),
        ("month", "by_month"),
    ):
        rows = dashboard[rows_key]
        for row in rows if isinstance(rows, list) else []:
            insert_child_row(
                db,
                "portal_usage_lines",
                {
                    "snapshot_id": snapshot_id,
                    "dimension": dimension,
                    "dimension_key": str(row["dimension_key"]),
                    "deliveries": int(row["deliveries"]),
                    "planned_pieces": int(row["planned_pieces"]),
                    "delivered_pieces": int(row["delivered_pieces"]),
                    "collected_pieces": int(row["collected_pieces"]),
                    "shortage_pieces": int(row["shortage_pieces"]),
                    "value_cents": int(row["value_cents"]),
                },
            )
    return get_snapshot(db, code)


def get_snapshot(db: Database, code: str) -> dict[str, object]:
    snapshot = fetch_coded(db, _SELECT, code, "portal usage snapshot")
    lines = db.query(
        "SELECT dimension, dimension_key, deliveries, planned_pieces,"
        " delivered_pieces, collected_pieces, shortage_pieces, value_cents"
        " FROM portal_usage_lines WHERE snapshot_id = ?"
        " ORDER BY dimension, dimension_key",
        (snapshot["id"],),
    )
    return {**snapshot, "lines": lines}


def list_snapshots(db: Database, customer_code: str | None = None, limit: int = 500) -> list[Row]:
    return list_rows(db, _SELECT, "x.code", limit, ("cu.code", customer_code))
