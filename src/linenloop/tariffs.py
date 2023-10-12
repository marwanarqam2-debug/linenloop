"""Time-of-use tariffs: bands, demand charges, billing, comparison.

A tariff is a set of weekday/time bands priced in millicents per kWh,
plus a demand charge (millicents per kW of peak interval demand) and
a standing charge per day. Bands never wrap midnight -- an overnight
cheap rate is two bands -- so coverage of the 7x1440 minute week is a
plain interval problem and gaps are reported exactly. Billing splits
each meter interval at band boundaries and midnights, allocating its
milli-kWh by minutes with largest-remainder conservation, then prices
each band once. Draft tariffs can be billed (that is the what-if);
retired ones cannot. Activation requires full-week coverage.
"""

from __future__ import annotations

from typing import Any

from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, ValidationError

KINDS = ("energy", "gas")
STATUSES = ("draft", "active", "retired")
TRANSITIONS = {"draft": ("active", "retired"), "active": ("retired",), "retired": ()}
_SELECT = (
    "SELECT t.*, p.code AS plant_code FROM energy_tariffs t LEFT JOIN plants p ON p.id = t.plant_id"
)


@mutation
def create_tariff(
    db: Database,
    actor: str,
    code: str,
    kind: str = "energy",
    plant_code: str | None = None,
    supplier: str = "",
    demand_millicents_per_kw: int = 0,
    standing_cents_per_day: int = 0,
    effective_from: str = "2027-01-01",
    effective_to: str | None = None,
) -> Row:
    kind = v.require_choice(kind, KINDS, "tariff kind")
    v.require_int(demand_millicents_per_kw, "demand charge (millicents/kW)", 0, 10**9)
    v.require_int(standing_cents_per_day, "standing charge (cents/day)", 0, 10**7)
    start = v.parse_date(effective_from, "effective from")
    end = v.parse_date(effective_to, "effective to") if effective_to else None
    if end is not None and end < start:
        raise ValidationError("effective to must not be before effective from")
    row_id = ec.insert_coded(
        db,
        "energy_tariffs",
        "tariff",
        {
            "code": code,
            "plant_id": ec.plant_id_for(db, plant_code),
            "kind": kind,
            "supplier": v.optional_text(supplier, "supplier", 120),
            "demand_millicents_per_kw": demand_millicents_per_kw,
            "standing_cents_per_day": standing_cents_per_day,
            "effective_from": start.isoformat(),
            "effective_to": end.isoformat() if end else None,
            "status": "draft",
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    ec.audit(db, actor, "tariff.create", "energy_tariff", row_id, {"code": code, "kind": kind})
    return get_tariff(db, code)


def get_tariff(db: Database, code: str) -> Row:
    return ec.get_coded(db, _SELECT + " WHERE t.code = ?", code, "tariff")


def list_tariffs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    where, params = (" WHERE t.status = ?", (cleaned,)) if cleaned else ("", ())
    return db.query(f"{_SELECT}{where} ORDER BY t.code LIMIT ?", (*params, limit))


def tariff_bands(db: Database, tariff_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM tariff_bands WHERE tariff_id = ? ORDER BY start_minute, name", (tariff_id,)
    )


@mutation
def add_band(
    db: Database,
    actor: str,
    tariff_code: str,
    name: str,
    weekdays: str,
    start: str,
    end: str,
    millicents_per_kwh: int,
) -> Row:
    tariff = get_tariff(db, tariff_code)
    if tariff["status"] == "retired":
        raise ConflictError(f"tariff {tariff_code} is retired; bands are frozen")
    name = v.require_code(name, "band name")
    mask = ec.weekday_mask(weekdays)
    start_min, end_min = ec.minute_of_day(start, "band start"), ec.minute_of_day(end, "band end")
    if end_min <= start_min:
        raise ValidationError("band end must be after band start; split overnight bands at 24:00")
    v.require_int(millicents_per_kwh, "band price (millicents/kWh)", 0, 10**9)
    for band in tariff_bands(db, int(tariff["id"])):
        overlaps = (
            int(band["weekday_mask"]) & mask
            and start_min < int(band["end_minute"])
            and int(band["start_minute"]) < end_min
        )
        if overlaps:
            raise ConflictError(f"band {name} overlaps band {band['name']} on {tariff_code}")
        if band["name"] == name:
            raise ConflictError(f"tariff {tariff_code} already has a band named {name}")
    cursor = db.execute(
        "INSERT INTO tariff_bands (tariff_id, name, weekday_mask, start_minute, end_minute,"
        " millicents_per_kwh) VALUES (?, ?, ?, ?, ?, ?)",
        (tariff["id"], name, mask, start_min, end_min, millicents_per_kwh),
    )
    ec.audit(
        db,
        actor,
        "tariff.band",
        "energy_tariff",
        int(tariff["id"]),
        {"band": name, "millicents_per_kwh": millicents_per_kwh},
    )
    return {
        "id": cursor.lastrowid,
        "tariff_code": tariff_code,
        "name": name,
        "weekdays": ec.mask_names(mask),
        "start": ec.clock(start_min),
        "end": ec.clock(end_min),
        "millicents_per_kwh": millicents_per_kwh,
    }


def coverage_gaps(bands: list[Row]) -> list[dict[str, Any]]:
    """Uncovered minute ranges per weekday, merged across equal days."""
    gaps: list[dict[str, Any]] = []
    for day in range(7):
        covered = sorted(
            (int(b["start_minute"]), int(b["end_minute"]))
            for b in bands
            if int(b["weekday_mask"]) & (1 << day)
        )
        cursor = 0
        for start_min, end_min in covered:
            if start_min > cursor:
                gaps.append(
                    {
                        "weekday": ec.WEEKDAY_NAMES[day],
                        "start": ec.clock(cursor),
                        "end": ec.clock(start_min),
                        "minutes": start_min - cursor,
                    }
                )
            cursor = max(cursor, end_min)
        if cursor < ec.MINUTES_PER_DAY:
            gaps.append(
                {
                    "weekday": ec.WEEKDAY_NAMES[day],
                    "start": ec.clock(cursor),
                    "end": "24:00",
                    "minutes": ec.MINUTES_PER_DAY - cursor,
                }
            )
    return gaps


def tariff_coverage(db: Database, code: str) -> dict[str, Any]:
    tariff = get_tariff(db, code)
    bands = tariff_bands(db, int(tariff["id"]))
    gaps = coverage_gaps(bands)
    return {
        "tariff_code": code,
        "status": tariff["status"],
        "bands": len(bands),
        "gap_minutes": sum(int(g["minutes"]) for g in gaps),
        "gaps": gaps,
        "complete": not gaps,
    }


@mutation
def set_tariff_status(db: Database, actor: str, code: str, status: str) -> Row:
    tariff = get_tariff(db, code)
    if status == "active":
        gaps = coverage_gaps(tariff_bands(db, int(tariff["id"])))
        if gaps:
            total = sum(int(g["minutes"]) for g in gaps)
            raise ConflictError(f"tariff {code} leaves {total} minute(s) a week unpriced")
    ec.move_status(
        db, actor, "energy_tariffs", "energy_tariff", "tariff", tariff, status, TRANSITIONS
    )
    return get_tariff(db, code)


def band_at(bands: list[Row], weekday: int, minute: int) -> Row | None:
    for band in bands:
        if int(band["weekday_mask"]) & (1 << weekday) and int(band["start_minute"]) <= minute < int(
            band["end_minute"]
        ):
            return band
    return None


def minute_prices(bands: list[Row], weekday: int) -> list[int]:
    """Millicents/kWh for each minute of a weekday; gaps refuse loudly."""
    prices: list[int] = []
    for minute in range(ec.MINUTES_PER_DAY):
        band = band_at(bands, weekday, minute)
        if band is None:
            raise ConflictError(
                f"no tariff band covers {ec.WEEKDAY_NAMES[weekday]} {ec.clock(minute)}"
            )
        prices.append(int(band["millicents_per_kwh"]))
    return prices


@mutation
def clone_tariff(
    db: Database, actor: str, source_code: str, new_code: str, supplier: str = ""
) -> Row:
    """Copy a tariff and its bands as a fresh draft for renegotiation."""
    source = get_tariff(db, source_code)
    created = create_tariff(
        db,
        actor,
        new_code,
        str(source["kind"]),
        str(source["plant_code"]) if source["plant_code"] else None,
        supplier or str(source["supplier"]),
        int(source["demand_millicents_per_kw"]),
        int(source["standing_cents_per_day"]),
        str(source["effective_from"]),
        str(source["effective_to"]) if source["effective_to"] else None,
    )
    for band in tariff_bands(db, int(source["id"])):
        db.execute(
            "INSERT INTO tariff_bands (tariff_id, name, weekday_mask, start_minute,"
            " end_minute, millicents_per_kwh) VALUES (?, ?, ?, ?, ?, ?)",
            (
                created["id"],
                band["name"],
                band["weekday_mask"],
                band["start_minute"],
                band["end_minute"],
                band["millicents_per_kwh"],
            ),
        )
    ec.audit(
        db,
        actor,
        "tariff.clone",
        "energy_tariff",
        int(created["id"]),
        {"source": source_code, "code": new_code},
    )
    return get_tariff(db, new_code)


def tariff_on(db: Database, kind: str, on: str, plant_code: str | None = None) -> Row:
    """Active tariff in force on a date; plant-specific beats global."""
    kind = v.require_choice(kind, KINDS, "tariff kind")
    day = v.parse_date(on, "date").isoformat()
    plant_id = ec.plant_id_for(db, plant_code)
    row = db.query_one(
        _SELECT + " WHERE t.kind = ? AND t.status = 'active' AND t.effective_from <= ?"
        " AND (t.effective_to IS NULL OR t.effective_to >= ?)"
        " AND (t.plant_id = ? OR t.plant_id IS NULL)"
        " ORDER BY (t.plant_id IS NULL), t.effective_from DESC LIMIT 1",
        (kind, day, day, plant_id),
    )
    if row is None:
        raise NotFoundError(f"no active {kind} tariff in force on {day}")
    return row
