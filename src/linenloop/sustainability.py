"""Utility intensity and carbon per kilogram washed.

Intensity divides metered batch consumption (measured or allocated,
labelled as such in telemetry) by the load weight of the batches that
consumed it, grouped by plant and wash programme. Carbon applies
operator-entered emission factors -- grams CO2e per utility unit,
with the factor's source recorded -- to the same quantities; kinds
with no factor in force are reported as unfactored rather than
silently treated as zero-carbon. Targets are per plant and metric
(water, energy or carbon per kg) and are judged against the same
intensity arithmetic.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code, insert_audited, insert_coded
from linenloop.telemetry import METER_KINDS

METRICS = ("water_per_kg", "energy_per_kg", "gas_per_kg", "carbon_per_kg")
_METRIC_KIND = {"water_per_kg": "water", "energy_per_kg": "energy", "gas_per_kg": "gas"}


@mutation
def set_emission_factor(
    db: Database,
    actor: str,
    utility_kind: str,
    grams_co2e_per_unit: int,
    effective_from: str,
    source: str,
) -> Row:
    kind = v.require_choice(utility_kind, METER_KINDS, "utility kind")
    v.require_int(grams_co2e_per_unit, "grams CO2e per unit", minimum=0)
    effective = v.parse_date(effective_from, "effective from")
    source = v.require_text(source, "factor source")
    existing = db.query_one(
        "SELECT id FROM emission_factors WHERE utility_kind = ? AND effective_from = ?",
        (kind, effective.isoformat()),
    )
    if existing:
        raise ConflictError(f"a {kind} factor already applies from {effective}")
    insert_audited(
        db,
        actor,
        "emission_factors",
        "emission_factor",
        "sustainability.factor",
        {
            "utility_kind": kind,
            "grams_co2e_per_unit": grams_co2e_per_unit,
            "effective_from": effective.isoformat(),
            "source": source,
            "created_at": utc_now(),
        },
        {"kind": kind, "grams": grams_co2e_per_unit, "source": source},
        allowed=frozenset({"emission_factors"}),
    )
    return {
        "utility_kind": kind,
        "grams_co2e_per_unit": grams_co2e_per_unit,
        "effective_from": effective.isoformat(),
        "source": source,
    }


def list_emission_factors(db: Database) -> list[Row]:
    return db.query(
        "SELECT utility_kind, grams_co2e_per_unit, effective_from, source"
        " FROM emission_factors ORDER BY utility_kind, effective_from"
    )


def factor_on(db: Database, utility_kind: str, on: str) -> Row | None:
    """The factor in force for a kind on a date, or None."""
    return db.query_one(
        "SELECT utility_kind, grams_co2e_per_unit, effective_from, source"
        " FROM emission_factors WHERE utility_kind = ? AND effective_from <= ?"
        " ORDER BY effective_from DESC LIMIT 1",
        (utility_kind, v.parse_date(on, "date").isoformat()),
    )


def _batch_loads(db: Database, start: str, end: str) -> dict[int, Row]:
    rows = db.query(
        "SELECT b.id, b.code, b.program, COALESCE(p.code, '') AS plant_code,"
        " substr(b.finished_at, 1, 10) AS finished_on,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams"
        " FROM wash_batches b"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY b.id",
        (start, end),
    )
    return {int(row["id"]): row for row in rows}


def intensity(
    db: Database, period_start: str, period_end: str, plant_code: str | None = None
) -> list[dict[str, Any]]:
    """Water/energy/carbon per kg by plant and programme.

    Quantities are milli-units per kilogram in ``milli_per_kg`` so the
    arithmetic stays integer: milli-litres per kg for water,
    milli-kWh per kg for energy and gas, grams CO2e per kg for carbon.
    """
    start, end = v.parse_period(period_start, period_end)
    loads = _batch_loads(db, start.isoformat(), end.isoformat())
    metering = db.query(
        "SELECT bm.batch_id, bm.kind, bm.quantity_milli, bm.source"
        " FROM batch_metering bm JOIN wash_batches b ON b.id = bm.batch_id"
        " WHERE substr(b.finished_at, 1, 10) BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()),
    )
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for batch in loads.values():
        if plant_code is not None and batch["plant_code"] != plant_code:
            continue
        key = (str(batch["plant_code"]), str(batch["program"]))
        group = groups.setdefault(
            key,
            {"plant_code": key[0], "program": key[1], "batches": 0, "load_grams": 0, "kinds": {}},
        )
        group["batches"] += 1
        group["load_grams"] += int(batch["load_grams"])
    unfactored: set[str] = set()
    for row in metering:
        batch_row: Row | None = loads.get(int(row["batch_id"]))
        if batch_row is None:
            continue
        if plant_code is not None and batch_row["plant_code"] != plant_code:
            continue
        group = groups[(str(batch_row["plant_code"]), str(batch_row["program"]))]
        kind = str(row["kind"])
        entry = group["kinds"].setdefault(
            kind, {"quantity_milli": 0, "measured_milli": 0, "allocated_milli": 0}
        )
        entry["quantity_milli"] += int(row["quantity_milli"])
        entry[f"{row['source']}_milli"] = entry.get(f"{row['source']}_milli", 0) + int(
            row["quantity_milli"]
        )
        factor: Row | None = factor_on(db, kind, str(batch_row["finished_on"]))
        if factor is None:
            unfactored.add(kind)
        else:
            carbon = group["kinds"].setdefault(
                "carbon", {"quantity_milli": 0, "measured_milli": 0, "allocated_milli": 0}
            )
            # milli-units x grams/unit = milli-grams; keep milli-grams
            # in quantity_milli so per-kg division stays exact.
            grams_milli = int(row["quantity_milli"]) * int(factor["grams_co2e_per_unit"])
            carbon["quantity_milli"] += grams_milli
    result: list[dict[str, Any]] = []
    for key in sorted(groups):
        group = groups[key]
        load_grams = int(group["load_grams"])
        kinds: dict[str, Any] = {}
        for kind, entry in sorted(group["kinds"].items()):
            kinds[kind] = {
                **entry,
                "milli_per_kg": (
                    entry["quantity_milli"] * 1000 // load_grams if load_grams else None
                ),
            }
        result.append({**group, "kinds": kinds, "unfactored_kinds": sorted(unfactored)})
    return result


@mutation
def set_target(
    db: Database,
    actor: str,
    code: str,
    metric: str,
    target_milli: int,
    period_start: str,
    period_end: str,
    plant_code: str | None = None,
) -> Row:
    code = v.require_code(code)
    metric = v.require_choice(metric, METRICS, "metric")
    v.require_int(target_milli, "target", minimum=1)
    start, end = v.parse_period(period_start, period_end)
    ensure_new_code(db, "sustainability_targets", code, "target")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    insert_coded(
        db,
        actor,
        "sustainability_targets",
        "sustainability_target",
        {
            "code": code,
            "plant_id": plant_id,
            "metric": metric,
            "target_milli": target_milli,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "created_at": utc_now(),
        },
        {"code": code, "metric": metric},
        action="sustainability.target",
    )
    return get_target(db, code)


def get_target(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT t.*, p.code AS plant_code FROM sustainability_targets t"
        " LEFT JOIN plants p ON p.id = t.plant_id WHERE t.code = ?",
        code,
        "target",
    )


def list_targets(db: Database) -> list[Row]:
    return db.query(
        "SELECT t.*, p.code AS plant_code FROM sustainability_targets t"
        " LEFT JOIN plants p ON p.id = t.plant_id ORDER BY t.period_start, t.code"
    )


def target_progress(db: Database, code: str) -> dict[str, Any]:
    """Actual intensity against one target over its period."""
    target = get_target(db, code)
    metric = str(target["metric"])
    kind = "carbon" if metric == "carbon_per_kg" else _METRIC_KIND[metric]
    rows = intensity(
        db,
        str(target["period_start"]),
        str(target["period_end"]),
        str(target["plant_code"]) if target["plant_code"] else None,
    )
    load_grams = sum(int(row["load_grams"]) for row in rows)
    quantity = sum(int(row["kinds"].get(kind, {}).get("quantity_milli", 0)) for row in rows)
    actual_milli = quantity * 1000 // load_grams if load_grams else None
    target_milli = int(target["target_milli"])
    return {
        "code": code,
        "metric": metric,
        "plant_code": target["plant_code"] or "",
        "period_start": target["period_start"],
        "period_end": target["period_end"],
        "target_milli": target_milli,
        "actual_milli_per_kg": actual_milli,
        "load_grams": load_grams,
        "met": actual_milli is not None and actual_milli <= target_milli,
        "variance_milli": (actual_milli - target_milli if actual_milli is not None else None),
    }
