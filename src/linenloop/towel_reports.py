"""Towel pool balances and loss reporting.

Conservation and clean cover per pool item, and loss/damage
rates per programme against their own ceilings with the
replacement charge attached. Undefined rates (nothing issued)
are reported as such, never as zero.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.hospitality_common import bps_of
from linenloop.towel_programmes import get_programme


def pool_balances(db: Database, programme_code: str) -> dict[str, Any]:
    """Conservation and clean-cover per pool item."""
    programme = get_programme(db, programme_code)
    items: list[dict[str, Any]] = []
    for row in programme["pool"]:
        accounted = sum(
            int(row[column])
            for column in (
                "clean_on_hand",
                "in_use",
                "soiled_awaiting",
                "in_laundry",
                "lost_total",
                "damaged_total",
            )
        )
        items.append(
            {
                "item_code": row["item_code"],
                "allocated_qty": int(row["allocated_qty"]),
                "accounted_qty": accounted,
                "conservation_gap": int(row["allocated_qty"]) - accounted,
                "clean_on_hand": int(row["clean_on_hand"]),
                "min_clean": int(row["min_clean"]),
                "below_min_clean": int(row["clean_on_hand"]) < int(row["min_clean"]),
                "in_use": int(row["in_use"]),
                "soiled_awaiting": int(row["soiled_awaiting"]),
                "in_laundry": int(row["in_laundry"]),
                "lost_total": int(row["lost_total"]),
                "damaged_total": int(row["damaged_total"]),
            }
        )
    clean_total = sum(item["clean_on_hand"] for item in items)
    expected = int(programme["expected_daily_issues"])
    return {
        "programme_code": programme_code,
        "status": programme["status"],
        "items": items,
        "clean_total": clean_total,
        "expected_daily_issues": expected,
        "clean_cover_days_milli": (clean_total * 1000 // expected) if expected else None,
        "below_min_items": [i["item_code"] for i in items if i["below_min_clean"]],
    }


def loss_report(
    db: Database, period_start: str, period_end: str, programme_code: str | None = None
) -> dict[str, Any]:
    """Loss and damage rates per programme against their ceilings."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT tp.code AS programme_code, tp.max_loss_bps,"
        " SUM(x.clean_issued) AS issued, SUM(x.lost_reported) AS lost,"
        " SUM(x.damaged_returned) AS damaged,"
        " SUM(x.lost_reported * i.replacement_cents) AS loss_charge_cents,"
        " SUM(x.guests_served) AS guests"
        " FROM towel_exchanges x JOIN towel_programmes tp ON tp.id = x.programme_id"
        " JOIN items i ON i.id = x.item_id"
        " WHERE x.exchanged_on BETWEEN ? AND ? AND (? IS NULL OR tp.code = ?)"
        " GROUP BY tp.code, tp.max_loss_bps ORDER BY tp.code",
        (start.isoformat(), end.isoformat(), programme_code, programme_code),
    )
    programmes: list[dict[str, Any]] = []
    for row in rows:
        loss_bps = bps_of(int(row["lost"]), int(row["issued"]))
        programmes.append(
            {
                "programme_code": row["programme_code"],
                "issued": int(row["issued"]),
                "lost": int(row["lost"]),
                "damaged": int(row["damaged"]),
                "guests_served": int(row["guests"]),
                "loss_bps": loss_bps,
                "damage_bps": bps_of(int(row["damaged"]), int(row["issued"])),
                "max_loss_bps": int(row["max_loss_bps"]),
                "breach": loss_bps is not None and loss_bps > int(row["max_loss_bps"]),
                "loss_charge_cents": int(row["loss_charge_cents"]),
            }
        )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "programmes": programmes,
        "breaches": [p["programme_code"] for p in programmes if p["breach"]],
        "total_loss_charge_cents": sum(p["loss_charge_cents"] for p in programmes),
    }
