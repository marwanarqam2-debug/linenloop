"""Linen demand derived from occupancy, persisted as a snapshot.

The derivation is the round-N par model pointed at a night instead
of a contract: occupied rooms x pieces per room x changeover share,
rounded up per room type and item. A demand run freezes that
arithmetic -- with the item weight and rental price of the day --
so a later price change or forecast revision cannot rewrite what
the plant was told to wash. Shortage comparison then reads the
frozen run against stock actually held, plant and customer side.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.hospitality_common import audit_create, ceil_div
from linenloop.occupancy import get_forecast
from linenloop.records import ensure_new_code, fetch_by_code, list_select


def pieces_for(occupied_rooms: int, pieces_per_room_milli: int, changeover_bps: int) -> int:
    """Ceiling of occupied x pieces/room x changeover share."""
    return ceil_div(occupied_rooms * pieces_per_room_milli * changeover_bps, 1000 * 10000)


def _room_type_items(db: Database, room_type_ids: list[int]) -> dict[int, list[Row]]:
    """Item lines for many room types in one query (no N+1)."""
    if not room_type_ids:
        return {}
    rows = db.query(
        "SELECT rtl.room_type_id, rtl.pieces_per_room_milli, i.id AS item_id,"
        " i.code AS item_code, i.weight_grams, i.rental_cents, i.status AS item_status"
        " FROM room_type_lines rtl JOIN items i ON i.id = rtl.item_id"
        " WHERE rtl.room_type_id IN (SELECT value FROM json_each(?)) ORDER BY i.code",
        (json.dumps(room_type_ids),),
    )
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["room_type_id"]), []).append(row)
    return grouped


def demand_totals(db: Database, forecast: Row) -> tuple[dict[tuple[str, int], Row], int]:
    """Per (date, item) demand for a forecast, plus room-nights.

    A room type with no item lines is a modelling hole, not zero
    demand: deriving past it would silently understate the wash.
    """
    lines = forecast["lines"]
    items_by_room = _room_type_items(db, sorted({int(line["room_type_id"]) for line in lines}))
    totals: dict[tuple[str, int], Row] = {}
    room_nights = 0
    for line in lines:
        room_nights += int(line["occupied_rooms"])
        item_lines = items_by_room.get(int(line["room_type_id"]), [])
        if not item_lines:
            raise StateError(
                f"room type {line['room_type_code']} has no item lines;"
                " demand cannot be derived for it"
            )
        for item_line in item_lines:
            if item_line["item_status"] != "active":
                raise StateError(
                    f"item {item_line['item_code']} is {item_line['item_status']};"
                    " demand derivation needs active items"
                )
            pieces = pieces_for(
                int(line["occupied_rooms"]),
                int(item_line["pieces_per_room_milli"]),
                int(line["changeover_bps"]),
            )
            key = (str(line["stay_date"]), int(item_line["item_id"]))
            bucket = totals.setdefault(
                key,
                {
                    "stay_date": key[0],
                    "item_id": key[1],
                    "item_code": item_line["item_code"],
                    "pieces": 0,
                    "weight_grams": 0,
                    "value_cents": 0,
                },
            )
            bucket["pieces"] = int(bucket["pieces"]) + pieces
            bucket["weight_grams"] = int(bucket["weight_grams"]) + pieces * int(
                item_line["weight_grams"]
            )
            bucket["value_cents"] = int(bucket["value_cents"]) + pieces * int(
                item_line["rental_cents"]
            )
    return totals, room_nights


@mutation
def derive_demand(db: Database, actor: str, code: str, forecast_code: str) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "occupancy_demand_runs", code, "demand run")
    forecast = get_forecast(db, forecast_code)
    if forecast["status"] != "published":
        raise StateError(
            f"forecast {forecast_code} is {forecast['status']}; demand derives from published"
        )
    totals, room_nights = demand_totals(db, forecast)
    cursor = db.execute(
        "INSERT INTO occupancy_demand_runs (code, forecast_id, total_pieces,"
        " total_weight_grams, total_value_cents, room_nights, stay_dates,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            forecast["id"],
            sum(int(row["pieces"]) for row in totals.values()),
            sum(int(row["weight_grams"]) for row in totals.values()),
            sum(int(row["value_cents"]) for row in totals.values()),
            room_nights,
            len({key[0] for key in totals}),
            actor,
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for key in sorted(totals):
        row = totals[key]
        db.execute(
            "INSERT INTO occupancy_demand_lines (run_id, stay_date, item_id, pieces,"
            " weight_grams, value_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id,
                row["stay_date"],
                row["item_id"],
                row["pieces"],
                row["weight_grams"],
                row["value_cents"],
            ),
        )
    audit_create(
        db, actor, "occupancy_demand_run", run_id, {"code": code, "forecast": forecast_code}
    )
    return get_demand_run(db, code)


_SELECT = (
    "SELECT r.*, f.code AS forecast_code, c.code AS customer_code,"
    " s.code AS site_code, p.code AS plant_code FROM occupancy_demand_runs r"
    " JOIN occupancy_forecasts f ON f.id = r.forecast_id"
    " JOIN customers c ON c.id = f.customer_id"
    " JOIN customer_sites s ON s.id = f.site_id"
    " JOIN plants p ON p.id = f.plant_id"
)


def get_demand_run(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE r.code = ?", code, "demand run")
    row["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM occupancy_demand_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.run_id = ?"
        " ORDER BY l.stay_date, i.code",
        (row["id"],),
    )
    return row


def list_demand_runs(db: Database, forecast_code: str | None = None, limit: int = 500) -> list[Row]:
    return list_select(db, _SELECT, "r.code", limit, ("f.code", forecast_code))


def demand_shortages(db: Database, code: str) -> dict[str, Any]:
    """Peak daily demand per item versus stock the plant/customer hold.

    Demand is per night, so the binding figure is the peak night,
    not the run total: stock turns over between nights, and summing
    a week of demand against one shelf would invent a shortage.
    """
    run = get_demand_run(db, code)
    forecast = get_forecast(db, str(run["forecast_code"]))
    peak = db.query(
        "SELECT i.code AS item_code, MAX(l.pieces) AS peak_pieces,"
        " SUM(l.pieces) AS total_pieces FROM occupancy_demand_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.run_id = ?"
        " GROUP BY i.code ORDER BY i.code",
        (run["id"],),
    )
    held: dict[str, dict[str, int]] = {}
    for row in db.query(
        "SELECT i.code AS item_code, sb.location, SUM(sb.quantity) AS qty"
        " FROM stock_balances sb JOIN items i ON i.id = sb.item_id"
        " WHERE (sb.location = 'plant' AND sb.plant_id = ?)"
        "    OR (sb.location = 'customer' AND sb.customer_id = ?)"
        " GROUP BY i.code, sb.location",
        (forecast["plant_id"], forecast["customer_id"]),
    ):
        held.setdefault(str(row["item_code"]), {})[str(row["location"])] = int(row["qty"])
    items: list[dict[str, Any]] = []
    for row in peak:
        pools = held.get(str(row["item_code"]), {})
        available = pools.get("plant", 0) + pools.get("customer", 0)
        shortage = max(0, int(row["peak_pieces"]) - available)
        items.append(
            {
                "item_code": row["item_code"],
                "peak_pieces": int(row["peak_pieces"]),
                "total_pieces": int(row["total_pieces"]),
                "plant_stock": pools.get("plant", 0),
                "customer_stock": pools.get("customer", 0),
                "shortage_pieces": shortage,
            }
        )
    return {
        "run_code": code,
        "forecast_code": run["forecast_code"],
        "items": items,
        "shortage_items": [i["item_code"] for i in items if i["shortage_pieces"] > 0],
    }


def plant_demand_on(db: Database, plant_id: int, day: str) -> tuple[int, int]:
    """Published-forecast demand (pieces, grams) for one plant/night.

    The staffing model reads this live rather than a frozen run, so
    a forecast revision moves the roster requirement with it.
    """
    forecasts = db.query(
        "SELECT id FROM occupancy_forecasts WHERE plant_id = ? AND status = 'published'"
        " AND period_start <= ? AND period_end >= ? ORDER BY code",
        (plant_id, day, day),
    )
    pieces = 0
    grams = 0
    for entry in forecasts:
        row = db.query_one("SELECT code FROM occupancy_forecasts WHERE id = ?", (entry["id"],))
        forecast = get_forecast(db, str(row["code"])) if row else None
        if forecast is None:
            continue
        totals, _ = demand_totals(db, forecast)
        for (stay_date, _item_id), bucket in totals.items():
            if stay_date == day:
                pieces += int(bucket["pieces"])
                grams += int(bucket["weight_grams"])
    return pieces, grams
