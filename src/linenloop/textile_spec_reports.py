"""Textile spec coverage and blend reports, split from textile_specs."""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.textile_specs import get_spec, spec_history


def compare_specs(db: Database, first_code: str, second_code: str) -> Row:
    """Field-by-field deltas between two specs (second minus first)."""
    first, second = get_spec(db, first_code), get_spec(db, second_code)
    numeric = (
        "gsm",
        "thread_count",
        "max_temp_c",
        "ph_max_tenths",
        "max_shrinkage_bps",
        "min_colourfastness_tenths",
        "min_tensile_newtons",
        "expected_life_washes",
    )
    fibres = sorted(set(first["blend"]) | set(second["blend"]))
    return {
        "first": first_code,
        "second": second_code,
        "same_item": first["item_id"] == second["item_id"],
        "weave": (first["weave"], second["weave"]),
        "deltas": {name: int(second[name]) - int(first[name]) for name in numeric},
        "fibre_deltas_bps": {
            f: int(second["blend"].get(f, 0)) - int(first["blend"].get(f, 0)) for f in fibres
        },
        "finishes_added": sorted(set(second["finishes"]) - set(first["finishes"])),
        "finishes_removed": sorted(set(first["finishes"]) - set(second["finishes"])),
    }


def spec_coverage(db: Database, as_of: str | None = None) -> list[Row]:
    """Active items and whether an approved spec covers them on a date."""
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    return db.query(
        "SELECT i.code AS item_code, i.category, i.wash_program,"
        " s.code AS spec_code, s.version AS spec_version"
        " FROM items i LEFT JOIN textile_specs s ON s.item_id = i.id"
        " AND s.status IN ('approved', 'superseded') AND s.effective_from <= ?"
        " AND (s.effective_to IS NULL OR s.effective_to >= ?)"
        " WHERE i.status = 'active' ORDER BY i.code",
        (day, day),
    )


def uncovered_items(db: Database, as_of: str | None = None) -> list[Row]:
    return [row for row in spec_coverage(db, as_of) if row["spec_code"] is None]


def spec_timeline(db: Database, item_code: str, as_of: str | None = None) -> Row:
    """Approved-spec coverage over time: gaps where no spec was in force."""
    history = [
        row for row in spec_history(db, item_code) if row["status"] in ("approved", "superseded")
    ]
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    gaps: list[Row] = []
    covered_days = 0
    cursor: date | None = None
    for row in history:
        start = date.fromisoformat(str(row["effective_from"]))
        end = date.fromisoformat(str(row["effective_to"])) if row["effective_to"] else day
        end = min(end, day)
        if cursor is not None and start > cursor + timedelta(days=1):
            gaps.append(
                {
                    "from": (cursor + timedelta(days=1)).isoformat(),
                    "to": (start - timedelta(days=1)).isoformat(),
                    "days": (start - cursor).days - 1,
                }
            )
        if end >= start:
            covered_days += (end - start).days + 1
        cursor = max(cursor, end) if cursor else end
    return {
        "item_code": item_code,
        "versions": len(history),
        "covered_days": covered_days,
        "gaps": gaps,
        "gap_days": sum(int(gap["days"]) for gap in gaps),
        "current_code": history[-1]["code"] if history else None,
    }


def items_by_fibre(db: Database, fibre: str, minimum_bps: int = 1) -> list[Row]:
    """Approved specs containing a fibre at or above a share."""
    fibre = v.require_choice(fibre, tc.FIBRES, "fibre")
    v.require_int(minimum_bps, "minimum bps", 1, 10000)
    return db.query(
        "SELECT s.code AS spec_code, i.code AS item_code, f.percent_bps"
        " FROM textile_spec_fibres f JOIN textile_specs s ON s.id = f.spec_id"
        " JOIN items i ON i.id = s.item_id"
        " WHERE s.status = 'approved' AND f.fibre = ? AND f.percent_bps >= ?"
        " ORDER BY f.percent_bps DESC, s.code",
        (fibre, minimum_bps),
    )


def blend_exposure(db: Database, as_of: str | None = None) -> list[Row]:
    """Stock-weighted fibre exposure across covered items.

    Purchasing cares about the blend of what is actually on shelves,
    not the average spec: each covered item contributes its stock
    pieces times its fibre shares, so a cotton price move can be
    sized against the fleet it touches.
    """
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    rows = db.query(
        "SELECT f.fibre, SUM(sb.quantity) AS pieces,"
        " SUM(sb.quantity * f.percent_bps) AS weighted"
        " FROM textile_specs s JOIN textile_spec_fibres f ON f.spec_id = s.id"
        " JOIN stock_balances sb ON sb.item_id = s.item_id"
        " WHERE s.status IN ('approved', 'superseded') AND s.effective_from <= ?"
        " AND (s.effective_to IS NULL OR s.effective_to >= ?)"
        " GROUP BY f.fibre ORDER BY weighted DESC",
        (day, day),
    )
    total = sum(int(r["weighted"]) for r in rows)
    return [
        {
            "fibre": r["fibre"],
            "stock_pieces": int(r["pieces"]),
            "exposure_bps": tc.share_bps(int(r["weighted"]), total),
        }
        for r in rows
    ]
