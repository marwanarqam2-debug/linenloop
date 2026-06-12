"""Plant telemetry: meters, readings, batch consumption, cost allocation.

Quantities are integer milli-units (milli-kWh, milli-litres) so meter
arithmetic never floats. Readings are cumulative and must not go
backwards; consumption is the delta. Where a batch has no sub-meter,
the plant meter's delta over a window is allocated across finished
batches by load weight -- labelled ``allocated``, never dressed up as
measured -- and the allocated total reconciles to the metered delta
exactly, remainder cents and milli-units included.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.laundry import get_batch
from linenloop.plants import get_plant
from linenloop.telemetry_meters import (
    KIND_UNITS,
    METER_KINDS,
    add_meter,
    consumption,
    get_meter,
    list_meters,
    record_reading,
)

# Meter names are re-exported from telemetry_meters (see its docstring).
__all__ = [
    "KIND_UNITS",
    "METER_KINDS",
    "add_meter",
    "allocate_meter_to_batches",
    "batch_cost",
    "consumption",
    "cost_cents",
    "get_meter",
    "intensity_report",
    "list_meters",
    "rate_on",
    "record_batch_metering",
    "record_reading",
    "set_utility_rate",
]


@mutation
def set_utility_rate(
    db: Database,
    actor: str,
    kind: str,
    millicents_per_unit: int,
    effective_from: str,
    plant_code: str | None = None,
) -> Row:
    kind = v.require_choice(kind, METER_KINDS, "meter kind")
    v.require_int(millicents_per_unit, "rate (millicents per unit)", 0, 10**9)
    start = v.parse_date(effective_from, "effective from")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    db.execute(
        "INSERT INTO utility_rates (kind, plant_id, millicents_per_unit, effective_from,"
        " created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(kind, plant_id, effective_from)"
        " DO UPDATE SET millicents_per_unit = excluded.millicents_per_unit",
        (kind, plant_id, millicents_per_unit, start.isoformat(), utc_now()),
    )
    db.audit(
        actor,
        "utility.rate_set",
        "utility_rate",
        None,
        {"kind": kind, "millicents_per_unit": millicents_per_unit},
    )
    return {
        "kind": kind,
        "plant_code": plant_code,
        "millicents_per_unit": millicents_per_unit,
        "effective_from": start.isoformat(),
    }


def rate_on(db: Database, kind: str, on: str, plant_code: str | None = None) -> int:
    """Millicents per unit in force; plant rate beats the global rate."""
    day = v.parse_date(on, "date").isoformat()
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    row = db.query_one(
        "SELECT millicents_per_unit FROM utility_rates WHERE kind = ?"
        " AND (plant_id = ? OR plant_id IS NULL) AND effective_from <= ?"
        " ORDER BY (plant_id IS NULL), effective_from DESC LIMIT 1",
        (kind, plant_id, day),
    )
    if row is None:
        raise NotFoundError(f"no {kind} utility rate in force on {day}")
    return int(row["millicents_per_unit"])


def cost_cents(quantity_milli: int, millicents_per_unit: int) -> int:
    """Milli-units at millicents per unit, rounded half up to cents."""
    return (quantity_milli * millicents_per_unit + 500_000) // 1_000_000


@mutation
def record_batch_metering(
    db: Database,
    actor: str,
    batch_code: str,
    kind: str,
    quantity_milli: int,
    on: str,
    meter_code: str | None = None,
) -> Row:
    batch = get_batch(db, batch_code)
    kind = v.require_choice(kind, METER_KINDS, "meter kind")
    v.require_int(quantity_milli, "quantity (milli)", 0, 10**12)
    meter_id = int(get_meter(db, meter_code)["id"]) if meter_code else None
    rate = rate_on(db, kind, on, batch["plant_code"])
    cents = cost_cents(quantity_milli, rate)
    db.execute(
        "INSERT INTO batch_metering (batch_id, meter_id, kind, quantity_milli, cost_cents,"
        " source, actor, created_at) VALUES (?, ?, ?, ?, ?, 'measured', ?, ?)"
        " ON CONFLICT(batch_id, kind, source) DO UPDATE SET"
        " quantity_milli = excluded.quantity_milli, cost_cents = excluded.cost_cents",
        (batch["id"], meter_id, kind, quantity_milli, cents, actor, utc_now()),
    )
    db.audit(
        actor,
        "batch.metering",
        "wash_batch",
        int(batch["id"]),
        {"kind": kind, "quantity_milli": quantity_milli, "cost_cents": cents},
    )
    return batch_cost(db, batch_code)


def allocate_meter_to_batches(
    db: Database, actor: str, meter_code: str, start: str, end: str
) -> list[Row]:
    """Spread a meter's window delta over finished batches by load weight.

    Largest-remainder rounding keeps the allocated milli-units summing
    to the metered delta exactly.
    """
    meter = get_meter(db, meter_code)
    total = consumption(db, meter_code, start, end)["consumption_milli"]
    batches = db.query(
        "SELECT b.id, b.code, COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams"
        " FROM wash_batches b LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.plant_id = ? AND b.status = 'done'"
        " AND substr(b.finished_at, 1, 10) BETWEEN substr(?, 1, 10) AND substr(?, 1, 10)"
        " GROUP BY b.id HAVING load_grams > 0 ORDER BY b.id",
        (meter["plant_id"], start, end),
    )
    if not batches:
        raise ConflictError(f"no finished batches with load at the meter's plant in {start}..{end}")
    weight_total = sum(int(row["load_grams"]) for row in batches)
    shares: list[tuple[int, int, Row]] = []
    allocated = 0
    for row in batches:
        exact = int(total) * int(row["load_grams"])
        base, remainder = divmod(exact, weight_total)
        shares.append((base, remainder, row))
        allocated += base
    leftover = int(total) - allocated
    order = sorted(range(len(shares)), key=lambda i: -shares[i][1])
    quantities = [share[0] for share in shares]
    for index in order[:leftover]:
        quantities[index] += 1
    rate = rate_on(
        db, str(meter["kind"]), end[:10], str(meter["plant_code"]) if meter["plant_code"] else None
    )
    results: list[Row] = []
    with db.write():
        for (_, _, row), quantity in zip(shares, quantities, strict=True):
            cents = cost_cents(quantity, rate)
            db.execute(
                "INSERT INTO batch_metering (batch_id, meter_id, kind, quantity_milli,"
                " cost_cents, source, actor, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'allocated', ?, ?)"
                " ON CONFLICT(batch_id, kind, source) DO UPDATE SET"
                " quantity_milli = excluded.quantity_milli, cost_cents = excluded.cost_cents",
                (row["id"], meter["id"], meter["kind"], quantity, cents, actor, utc_now()),
            )
            results.append(
                {
                    "batch_code": row["code"],
                    "kind": meter["kind"],
                    "quantity_milli": quantity,
                    "cost_cents": cents,
                    "source": "allocated",
                }
            )
        db.audit(
            actor,
            "meter.allocate",
            "meter",
            int(meter["id"]),
            {"batches": len(results), "consumption_milli": total},
        )
    return results


def batch_cost(db: Database, batch_code: str) -> Row:
    batch = get_batch(db, batch_code)
    rows = db.query(
        "SELECT kind, source, quantity_milli, cost_cents FROM batch_metering"
        " WHERE batch_id = ? ORDER BY kind, source",
        (batch["id"],),
    )
    total = sum(int(row["cost_cents"]) for row in rows)
    load_kg = int(batch["load_grams"]) / 1000
    return {
        "batch_code": batch_code,
        "program": batch["program"],
        "load_grams": batch["load_grams"],
        "metering": rows,
        "total_cost_cents": total,
        "cost_per_kg_cents": round(total / load_kg, 2) if load_kg else None,
    }


def intensity_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Utility intensity per kilogram washed, by plant and kind."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT COALESCE(p.code, 'unassigned') AS plant_code, bm.kind,"
        " SUM(bm.quantity_milli) AS quantity_milli, SUM(bm.cost_cents) AS cost_cents,"
        " COUNT(DISTINCT bm.batch_id) AS batches"
        " FROM batch_metering bm JOIN wash_batches b ON b.id = bm.batch_id"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY p.code, bm.kind ORDER BY p.code, bm.kind",
        (start.isoformat(), end.isoformat()),
    )
