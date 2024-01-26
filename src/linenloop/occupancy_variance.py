"""Forecast variance and accuracy scoring against actuals.

Signed, exact, and honest about undefined rates: a zero-actual
night has no percentage error, and a missing actual is counted,
never averaged away. Bias, MAE and MAPE are integer milli-rooms
and basis points computed from fractions, so no float rounding
decides whether a forecast was good.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.hospitality_common import (
    bps_of,
    parse_period_bounded,
    require_active_customer,
    require_active_site,
    round_half_up,
)
from linenloop.occupancy import get_forecast
from linenloop.occupancy_demand import pieces_for


def _line_demand_pieces(db: Database, room_type_id: int, occupied: int, changeover: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(pieces_per_room_milli), 0) AS milli"
        " FROM room_type_lines WHERE room_type_id = ?",
        (room_type_id,),
    )
    milli = int(row["milli"]) if row else 0
    return pieces_for(occupied, milli, changeover)


def forecast_variance(db: Database, forecast_code: str) -> dict[str, Any]:
    """Forecast versus actual per room-night, with demand impact."""
    forecast = get_forecast(db, forecast_code)
    if forecast["status"] not in ("published", "superseded"):
        raise ValidationError(
            f"forecast {forecast_code} is {forecast['status']}; variance scores published claims"
        )
    rows: list[dict[str, Any]] = []
    missing = 0
    for line in forecast["lines"]:
        actual = db.query_one(
            "SELECT * FROM occupancy_actuals WHERE room_type_id = ? AND stay_date = ?",
            (line["room_type_id"], line["stay_date"]),
        )
        forecast_pieces = _line_demand_pieces(
            db, int(line["room_type_id"]), int(line["occupied_rooms"]), int(line["changeover_bps"])
        )
        if actual is None:
            missing += 1
            rows.append(
                {
                    "stay_date": line["stay_date"],
                    "room_type_code": line["room_type_code"],
                    "forecast_occupied": int(line["occupied_rooms"]),
                    "actual_occupied": None,
                    "error_rooms": None,
                    "error_bps": None,
                    "forecast_pieces": forecast_pieces,
                    "actual_pieces": None,
                    "pieces_variance": None,
                    "missing_actual": True,
                }
            )
            continue
        error = int(line["occupied_rooms"]) - int(actual["occupied_rooms"])
        actual_pieces = _line_demand_pieces(
            db,
            int(line["room_type_id"]),
            int(actual["occupied_rooms"]),
            int(line["changeover_bps"]),
        )
        rows.append(
            {
                "stay_date": line["stay_date"],
                "room_type_code": line["room_type_code"],
                "forecast_occupied": int(line["occupied_rooms"]),
                "actual_occupied": int(actual["occupied_rooms"]),
                "error_rooms": error,
                "error_bps": bps_of(error, int(actual["occupied_rooms"])),
                "forecast_pieces": forecast_pieces,
                "actual_pieces": actual_pieces,
                "pieces_variance": forecast_pieces - actual_pieces,
                "missing_actual": False,
            }
        )
    scored = [row for row in rows if not row["missing_actual"]]
    return {
        "forecast_code": forecast_code,
        "status": forecast["status"],
        "room_nights": len(rows),
        "scored_room_nights": len(scored),
        "missing_actuals": missing,
        "bias_rooms": sum(int(row["error_rooms"]) for row in scored),
        "pieces_variance": sum(int(row["pieces_variance"]) for row in scored),
        "rows": rows,
    }


def forecast_accuracy(
    db: Database, customer_code: str, site_code: str, period_start: str, period_end: str
) -> dict[str, Any]:
    """Bias / MAE / MAPE over every scored claim at a site in a period."""
    customer = require_active_customer(db, customer_code)
    site = require_active_site(db, customer_code, site_code)
    start, end, _days = parse_period_bounded(period_start, period_end, 366)
    rows = db.query(
        "SELECT l.occupied_rooms AS forecast_occupied, a.occupied_rooms AS actual_occupied"
        " FROM occupancy_forecast_lines l"
        " JOIN occupancy_forecasts f ON f.id = l.forecast_id"
        "   AND f.status IN ('published', 'superseded')"
        " LEFT JOIN occupancy_actuals a ON a.room_type_id = l.room_type_id"
        "   AND a.stay_date = l.stay_date"
        " WHERE f.customer_id = ? AND f.site_id = ? AND l.stay_date BETWEEN ? AND ?"
        " ORDER BY l.stay_date",
        (customer["id"], site["id"], start.isoformat(), end.isoformat()),
    )
    scored = [row for row in rows if row["actual_occupied"] is not None]
    errors = [int(row["forecast_occupied"]) - int(row["actual_occupied"]) for row in scored]
    mape_terms = [
        Fraction(abs(error) * 10000, int(row["actual_occupied"]))
        for error, row in zip(errors, scored, strict=True)
        if int(row["actual_occupied"]) != 0
    ]
    within = sum(
        1
        for error, row in zip(errors, scored, strict=True)
        if int(row["actual_occupied"]) != 0
        and abs(error) * 10000 <= int(row["actual_occupied"]) * 500
    )
    return {
        "customer_code": customer_code,
        "site_code": site_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "claims": len(rows),
        "scored": len(scored),
        "missing_actuals": len(rows) - len(scored),
        "zero_actual_nights": sum(1 for row in scored if int(row["actual_occupied"]) == 0),
        "bias_rooms": sum(errors),
        "mae_milli_rooms": (
            round_half_up(Fraction(sum(abs(e) for e in errors) * 1000, len(errors)))
            if errors
            else None
        ),
        "mape_bps": (
            round_half_up(sum(mape_terms, Fraction(0)) / len(mape_terms)) if mape_terms else None
        ),
        "within_5pct": within,
    }
