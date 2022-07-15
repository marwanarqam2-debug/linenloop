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
from linenloop.machines import get_machine
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code, optional_where

METER_KINDS = ("energy", "water", "gas", "chemical", "steam")
KIND_UNITS = {
    "energy": "kWh",
    "water": "litre",
    "gas": "kWh",
    "chemical": "ml",
    "steam": "kg",
}

_SELECT = (
    "SELECT m.*, p.code AS plant_code, mc.code AS machine_code FROM meters m"
    " LEFT JOIN plants p ON p.id = m.plant_id"
    " LEFT JOIN machines mc ON mc.id = m.machine_id"
)


@mutation
def add_meter(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    plant_code: str | None = None,
    machine_code: str | None = None,
) -> Row:
    code = v.require_code(code, "meter code")
    ensure_new_code(db, "meters", code, "meter code")
    kind = v.require_choice(kind, METER_KINDS, "meter kind")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    machine_id = None
    if machine_code:
        machine = get_machine(db, machine_code)
        machine_id = int(machine["id"])
        if plant_id is None:
            plant_id = int(machine["plant_id"])
        elif int(machine["plant_id"]) != plant_id:
            raise ConflictError(f"machine {machine_code} is not at plant {plant_code}")
    if plant_id is None:
        raise ConflictError("a meter belongs to a plant or a machine")
    cursor = db.execute(
        "INSERT INTO meters (code, plant_id, machine_id, kind, unit, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (code, plant_id, machine_id, kind, KIND_UNITS[kind], utc_now()),
    )
    db.audit(actor, "meter.add", "meter", cursor.lastrowid, {"kind": kind})
    return get_meter(db, code)


def get_meter(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE m.code = ?", code, "meter", "meter code")


def list_meters(
    db: Database, plant_code: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if kind is not None:
        kind = v.require_choice(kind, METER_KINDS, "meter kind")
    where, params = optional_where(("p.code", plant_code), ("m.kind", kind))
    return db.query(f"{_SELECT}{where} ORDER BY m.code LIMIT ?", (*params, limit))


@mutation
def record_reading(
    db: Database,
    actor: str,
    meter_code: str,
    read_at: str,
    cumulative_milli: int,
    note: str = "",
) -> Row:
    meter = get_meter(db, meter_code)
    v.require_int(cumulative_milli, "cumulative reading (milli)", 0, 10**15)
    stamp = v.parse_moment(read_at, "read at").isoformat()
    previous = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at < ? ORDER BY read_at DESC LIMIT 1",
        (meter["id"], stamp),
    )
    if previous and cumulative_milli < int(previous["cumulative_milli"]):
        raise ConflictError(
            f"meter {meter_code} reading {cumulative_milli} goes backwards from"
            f" {previous['cumulative_milli']} at {previous['read_at']};"
            " record a meter replacement instead"
        )
    following = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at > ? ORDER BY read_at LIMIT 1",
        (meter["id"], stamp),
    )
    if following and cumulative_milli > int(following["cumulative_milli"]):
        raise ConflictError(
            f"meter {meter_code} reading {cumulative_milli} exceeds the later"
            f" {following['cumulative_milli']} at {following['read_at']}"
        )
    cursor = db.execute(
        "INSERT INTO meter_readings (meter_id, read_at, cumulative_milli, actor, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            meter["id"],
            stamp,
            cumulative_milli,
            actor,
            v.optional_text(note, "note", 200),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "meter.reading",
        "meter",
        int(meter["id"]),
        {"read_at": stamp, "cumulative_milli": cumulative_milli},
    )
    return {
        "id": cursor.lastrowid,
        "meter_code": meter_code,
        "read_at": stamp,
        "cumulative_milli": cumulative_milli,
        "unit": meter["unit"],
    }


def consumption(db: Database, meter_code: str, start: str, end: str) -> Row:
    """Metered delta between the readings bracketing a window."""
    meter = get_meter(db, meter_code)
    start = v.parse_moment(start, "window start").isoformat()
    end = v.parse_moment(end, "window end").isoformat()
    opening = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at <= ? ORDER BY read_at DESC LIMIT 1",
        (meter["id"], start),
    )
    closing = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at <= ? ORDER BY read_at DESC LIMIT 1",
        (meter["id"], end),
    )
    if opening is None or closing is None or opening["read_at"] == closing["read_at"]:
        raise NotFoundError(f"meter {meter_code} lacks readings bracketing {start}..{end}")
    delta = int(closing["cumulative_milli"]) - int(opening["cumulative_milli"])
    return {
        "meter_code": meter_code,
        "kind": meter["kind"],
        "unit": meter["unit"],
        "opening_milli": opening["cumulative_milli"],
        "closing_milli": closing["cumulative_milli"],
        "consumption_milli": delta,
        "consumption_units": delta / 1000,
    }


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
