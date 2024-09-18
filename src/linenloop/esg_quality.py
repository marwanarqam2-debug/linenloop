"""ESG data quality: coverage of metering, factors, mappings, load.

An inventory is only as good as the records under it. This module
answers the questions an assurer asks before trusting a total:
which finished batches in the period have no metering at all,
which metered batches carry no load weight (so intensity would
divide by a partial denominator), which utility kinds lack a
factor or a scope mapping in force on a stated date, and how old
the factors in force are. It also breaks a period inventory down
by plant and by category from the same computation reports use,
so the breakdowns reconcile to the headline total by construction.
Nothing here writes; every figure names its gap instead of
smoothing over it.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.esg_common import parse_scopes, plant_id_for, ratio_bps
from linenloop.esg_inventory import compute_inventory, mapping_on
from linenloop.sustainability import factor_on
from linenloop.telemetry import METER_KINDS


def metering_coverage(
    db: Database, period_start: str, period_end: str, plant_code: str
) -> dict[str, Any]:
    """Finished batches in the boundary, and how many are metered."""
    start, end = v.parse_period(period_start, period_end)
    plant_id = plant_id_for(db, plant_code)
    rows = db.query(
        "SELECT b.code, COALESCE(p.code, '') AS plant_code,"
        " (SELECT COUNT(*) FROM batch_metering bm WHERE bm.batch_id = b.id) AS metering_rows,"
        " COALESCE((SELECT SUM(wl.quantity * i.weight_grams) FROM wash_lines wl"
        " JOIN items i ON i.id = wl.item_id WHERE wl.batch_id = b.id), 0) AS load_grams"
        " FROM wash_batches b LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR b.plant_id = ?) ORDER BY b.code",
        (start.isoformat(), end.isoformat(), plant_id, plant_id),
    )
    unmetered = [str(r["code"]) for r in rows if int(r["metering_rows"]) == 0]
    loadless = [
        str(r["code"]) for r in rows if int(r["metering_rows"]) > 0 and int(r["load_grams"]) == 0
    ]
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "plant_code": plant_code.strip(),
        "batches": len(rows),
        "metered_batches": len(rows) - len(unmetered),
        "unmetered_batches": unmetered,
        "metered_without_load": loadless,
        "coverage_bps": ratio_bps(len(rows) - len(unmetered), len(rows)),
        "load_grams": sum(int(r["load_grams"]) for r in rows),
        "complete": bool(rows) and not unmetered and not loadless,
    }


def factor_coverage(db: Database, on: str) -> dict[str, Any]:
    """Per-kind factor and mapping in force on a date, with factor age."""
    as_of = v.parse_date(on, "as of")
    kinds: list[dict[str, Any]] = []
    for kind in METER_KINDS:
        factor = factor_on(db, kind, as_of.isoformat())
        mapping = mapping_on(db, kind, as_of.isoformat())
        kinds.append(
            {
                "utility_kind": kind,
                "factor_grams_per_unit": (int(factor["grams_co2e_per_unit"]) if factor else None),
                "factor_source": str(factor["source"]) if factor else "",
                "factor_effective_from": (str(factor["effective_from"]) if factor else ""),
                "factor_age_days": (
                    (as_of - v.parse_date(str(factor["effective_from"]))).days if factor else None
                ),
                "scope": int(mapping["scope"]) if mapping else None,
                "category": str(mapping["category"]) if mapping else "",
            }
        )
    return {
        "as_of": as_of.isoformat(),
        "kinds": kinds,
        "kinds_without_factor": [
            k["utility_kind"] for k in kinds if k["factor_grams_per_unit"] is None
        ],
        "kinds_without_mapping": [k["utility_kind"] for k in kinds if k["scope"] is None],
        "complete": all(
            k["factor_grams_per_unit"] is not None and k["scope"] is not None for k in kinds
        ),
    }


def plant_breakdown(
    db: Database, period_start: str, period_end: str, scopes: str
) -> dict[str, Any]:
    """Period inventory per plant; plants sum to the ALL boundary.

    Batches with no plant are reported under ``UNASSIGNED`` rather
    than dropped, so the breakdown always reconciles to the
    all-plants total and the gap is visible.
    """
    parsed = parse_scopes(scopes)
    plants = db.query("SELECT code FROM plants ORDER BY code")
    rows: list[dict[str, Any]] = []
    for plant in plants:
        inventory = compute_inventory(db, period_start, period_end, str(plant["code"]), parsed)
        rows.append(_breakdown_row(str(plant["code"]), inventory))
    everything = compute_inventory(db, period_start, period_end, "ALL", parsed)
    assigned = sum(int(row["total_grams_milli"]) for row in rows)
    unassigned = int(everything["total_grams_milli"]) - assigned
    if unassigned or int(everything["batches"]) != sum(int(r["batches"]) for r in rows):
        rows.append(
            {
                "plant_code": "UNASSIGNED",
                "total_grams_milli": unassigned,
                "scope1_grams_milli": None,
                "scope2_grams_milli": None,
                "scope3_grams_milli": None,
                "load_grams": int(everything["load_grams"])
                - sum(int(r["load_grams"]) for r in rows),
                "batches": int(everything["batches"]) - sum(int(r["batches"]) for r in rows),
                "unfactored_kinds": everything["unfactored_kinds"],
            }
        )
    return {
        "period_start": everything["period_start"],
        "period_end": everything["period_end"],
        "included_scopes": list(parsed),
        "plants": rows,
        "total_grams_milli": int(everything["total_grams_milli"]),
        "reconciled": sum(int(r["total_grams_milli"]) for r in rows)
        == int(everything["total_grams_milli"]),
    }


def _breakdown_row(plant_code: str, inventory: dict[str, Any]) -> dict[str, Any]:
    return {
        "plant_code": plant_code,
        "total_grams_milli": int(inventory["total_grams_milli"]),
        "scope1_grams_milli": int(inventory["scope1_grams_milli"]),
        "scope2_grams_milli": int(inventory["scope2_grams_milli"]),
        "scope3_grams_milli": int(inventory["scope3_grams_milli"]),
        "load_grams": int(inventory["load_grams"]),
        "batches": int(inventory["batches"]),
        "unfactored_kinds": inventory["unfactored_kinds"],
    }


def category_breakdown(
    db: Database, period_start: str, period_end: str, plant_code: str, scopes: str
) -> dict[str, Any]:
    """Period inventory grouped by scope and category, with shares."""
    parsed = parse_scopes(scopes)
    inventory = compute_inventory(db, period_start, period_end, plant_code, parsed)
    grouped: dict[tuple[int, str], dict[str, Any]] = {}
    for line in inventory["lines"]:
        key = (int(line["scope"]), str(line["category"]))
        entry = grouped.setdefault(
            key,
            {
                "scope": key[0],
                "category": key[1],
                "grams_milli": 0,
                "quantity_milli": 0,
                "utility_kinds": set(),
                "included": bool(line["included"]),
            },
        )
        entry["grams_milli"] += int(line["grams_milli"])
        entry["quantity_milli"] += int(line["quantity_milli"])
        entry["utility_kinds"].add(str(line["utility_kind"]))
    total = int(inventory["total_grams_milli"])
    categories = []
    for key in sorted(grouped):
        entry = grouped[key]
        categories.append(
            {
                **entry,
                "utility_kinds": sorted(entry["utility_kinds"]),
                "share_of_total_bps": ratio_bps(int(entry["grams_milli"]), total)
                if entry["included"]
                else None,
            }
        )
    return {
        "period_start": inventory["period_start"],
        "period_end": inventory["period_end"],
        "plant_code": inventory["plant_code"],
        "included_scopes": list(parsed),
        "categories": categories,
        "total_grams_milli": total,
        "excluded_grams_milli": inventory["excluded_grams_milli"],
        "uncategorised_grams_milli": inventory["uncategorised_grams_milli"],
        "unfactored_kinds": inventory["unfactored_kinds"],
    }


def quality_summary(
    db: Database, period_start: str, period_end: str, plant_code: str
) -> dict[str, Any]:
    """Metering coverage plus factor/mapping coverage at period end."""
    coverage = metering_coverage(db, period_start, period_end, plant_code)
    factors = factor_coverage(db, period_end)
    return {
        "period_start": coverage["period_start"],
        "period_end": coverage["period_end"],
        "plant_code": coverage["plant_code"],
        "metering": coverage,
        "factors": factors,
        "complete": bool(coverage["complete"] and factors["complete"]),
    }


def stale_factors(db: Database, as_of: str, max_age_days: int) -> dict[str, Any]:
    """Kinds whose factor in force is older than a stated maximum age.

    The threshold is explicit -- the software has no opinion about
    how old a factor may be before it stops representing the grid
    or the boiler -- and kinds with no factor at all are listed
    separately from kinds whose factor is merely old.
    """
    v.require_int(max_age_days, "maximum factor age days", 0, 36500)
    coverage = factor_coverage(db, as_of)
    stale = [
        kind
        for kind in coverage["kinds"]
        if kind["factor_age_days"] is not None and int(kind["factor_age_days"]) > max_age_days
    ]
    return {
        "as_of": coverage["as_of"],
        "max_age_days": max_age_days,
        "stale_kinds": stale,
        "kinds_without_factor": coverage["kinds_without_factor"],
        "complete": not stale and not coverage["kinds_without_factor"],
    }
