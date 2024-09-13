"""Emission inventory over recorded batch metering.

The inventory reads what the plant already recorded -- batch
metering quantities (measured or allocated, as labelled in
telemetry) on batches finished in the period -- and applies the
emission factor in force on each batch's finish date, exactly as
:mod:`linenloop.sustainability` does for intensity. Nothing is
re-recorded and no factor is invented: a kind with no factor in
force contributes its quantity to an unfactored line and is named,
and a kind with no scope mapping in force lands in an
uncategorised line (scope 0) that no total includes. Lines snapshot
factor value, source and effective date, so a generated report
keeps its provenance even after factors move on.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import round_div
from linenloop.db import Database, Row
from linenloop.end_of_life import disposal_summary
from linenloop.esg_common import meter_kind, plant_id_for
from linenloop.sustainability import factor_on

LineKey = tuple[int, str, str, int | None, str, str]


def mapping_on(db: Database, utility_kind: str, on: str) -> Row | None:
    """The scope mapping in force for a kind on a date, or None."""
    return db.query_one(
        "SELECT utility_kind, scope, category, effective_from, rationale"
        " FROM esg_scope_mappings WHERE utility_kind = ? AND effective_from <= ?"
        " ORDER BY effective_from DESC LIMIT 1",
        (meter_kind(utility_kind), v.parse_date(on, "date").isoformat()),
    )


def _metering_rows(db: Database, start: str, end: str, plant_id: int | None) -> list[Row]:
    return db.query(
        "SELECT bm.id, bm.batch_id, b.code AS batch_code, bm.kind,"
        " bm.quantity_milli, bm.source, substr(b.finished_at, 1, 10) AS finished_on,"
        " COALESCE(p.code, '') AS plant_code"
        " FROM batch_metering bm JOIN wash_batches b ON b.id = bm.batch_id"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR b.plant_id = ?)"
        " ORDER BY bm.id",
        (start, end, plant_id, plant_id),
    )


def _load(db: Database, start: str, end: str, plant_id: int | None) -> tuple[int, int]:
    row = db.query_one(
        "SELECT COUNT(DISTINCT b.id) AS batches,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams"
        " FROM wash_batches b"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR b.plant_id = ?)",
        (start, end, plant_id, plant_id),
    )
    if row is None:  # pragma: no cover - aggregate always returns a row
        return 0, 0
    return int(row["batches"]), int(row["load_grams"])


def compute_inventory(
    db: Database,
    period_start: str,
    period_end: str,
    plant_code: str,
    included_scopes: tuple[int, ...],
) -> dict[str, Any]:
    """Aggregate the period inventory into report lines and totals.

    ``plant_code`` is a plant code or ``ALL``; ``included_scopes``
    decides which categorised scopes enter the total. Excluded-scope
    and uncategorised grams are reported beside the total, and
    unfactored kinds are named with their quantities, so the lines
    always reconcile: included + excluded + uncategorised is every
    factored gram in the boundary.
    """
    start, end = v.parse_period(period_start, period_end)
    plant_id = plant_id_for(db, plant_code)
    lines: dict[LineKey, dict[str, Any]] = {}
    unfactored: dict[str, int] = {}
    for row in _metering_rows(db, start.isoformat(), end.isoformat(), plant_id):
        kind = str(row["kind"])
        finished_on = str(row["finished_on"])
        quantity_milli = int(row["quantity_milli"])
        factor = factor_on(db, kind, finished_on)
        mapping = mapping_on(db, kind, finished_on)
        scope = int(mapping["scope"]) if mapping else 0
        category = str(mapping["category"]) if mapping else "uncategorised"
        if factor is None:
            unfactored[kind] = unfactored.get(kind, 0) + quantity_milli
            grams_milli = 0
            factor_grams: int | None = None
            factor_source = ""
            factor_from = ""
        else:
            factor_grams = int(factor["grams_co2e_per_unit"])
            # milli-units x grams/unit = milli-grams, exact.
            grams_milli = quantity_milli * factor_grams
            factor_source = str(factor["source"])
            factor_from = str(factor["effective_from"])
        key: LineKey = (scope, category, kind, factor_grams, factor_source, factor_from)
        line = lines.setdefault(
            key,
            {
                "scope": scope,
                "category": category,
                "utility_kind": kind,
                "quantity_milli": 0,
                "grams_milli": 0,
                "factor_grams_per_unit": factor_grams,
                "factor_source": factor_source,
                "factor_effective_from": factor_from,
                "metering_rows": 0,
                "included": 1 if scope in included_scopes else 0,
            },
        )
        line["quantity_milli"] += quantity_milli
        line["grams_milli"] += grams_milli
        line["metering_rows"] += 1
    ordered = [lines[key] for key in sorted(lines, key=lambda k: (k[0], k[1], k[2], k[5]))]
    scope_totals = {
        scope: sum(int(line["grams_milli"]) for line in ordered if line["scope"] == scope)
        for scope in (1, 2, 3)
    }
    total = sum(scope_totals[scope] for scope in included_scopes)
    excluded = sum(scope_totals[scope] for scope in (1, 2, 3) if scope not in included_scopes)
    uncategorised = sum(int(line["grams_milli"]) for line in ordered if line["scope"] == 0)
    batches, load_grams = _load(db, start.isoformat(), end.isoformat(), plant_id)
    disposals = disposal_summary(db, start.isoformat(), end.isoformat())
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "plant_code": plant_code.strip(),
        "included_scopes": list(included_scopes),
        "lines": ordered,
        "scope1_grams_milli": scope_totals[1],
        "scope2_grams_milli": scope_totals[2],
        "scope3_grams_milli": scope_totals[3],
        "total_grams_milli": total,
        "excluded_grams_milli": excluded,
        "uncategorised_grams_milli": uncategorised,
        "unfactored_kinds": sorted(unfactored),
        "unfactored_quantity_milli": dict(sorted(unfactored.items())),
        "load_grams": load_grams,
        "batches": batches,
        "intensity_grams_milli_per_kg": (
            round_div(total * 1000, load_grams) if load_grams else None
        ),
        "disposal_grams": int(disposals["total_weight_grams"]),
        "disposal_diversion_bps": disposals["diversion_bps"],
        "complete": not unfactored and uncategorised == 0,
    }


def preview_inventory(
    db: Database, period_start: str, period_end: str, plant_code: str, scopes: str
) -> dict[str, Any]:
    """Inventory preview for explicit boundary choices, storing nothing."""
    from linenloop.esg_common import parse_scopes

    return compute_inventory(db, period_start, period_end, plant_code, parse_scopes(scopes))
