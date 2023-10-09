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

from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.telemetry import get_meter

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


def _split_interval(start: datetime, minutes: int, bands: list[Row]) -> list[tuple[Row, int]]:
    """Split an interval at band edges/midnights into (band, minutes)."""
    pieces: list[tuple[Row, int]] = []
    cursor, remaining = start, minutes
    while remaining > 0:
        minute = cursor.hour * 60 + cursor.minute
        band = band_at(bands, cursor.weekday(), minute)
        if band is None:
            raise ConflictError(f"no tariff band covers {cursor.isoformat(timespec='minutes')}")
        span = min(remaining, int(band["end_minute"]) - minute)
        pieces.append((band, span))
        cursor += timedelta(minutes=span)
        remaining -= span
    return pieces


def bill_intervals(
    tariff: Row, bands: list[Row], intervals: list[tuple[datetime, int, int]], days: int
) -> dict[str, Any]:
    """Price (start, minutes, milli-kWh) intervals under one tariff.

    Pure arithmetic: demand is the peak interval-average power, so a
    short spike inside a long reading interval is averaged away --
    the honest limit of cumulative meter data, stated in the docs.
    """
    if tariff["status"] == "retired":
        raise ConflictError(f"tariff {tariff['code']} is retired and cannot bill")
    v.require_int(days, "billing days", 0, 3660)
    per_band: dict[str, dict[str, int]] = {}
    total_milli = peak_milli_kw = 0
    for start, minutes, milli_kwh in intervals:
        v.require_int(minutes, "interval minutes", 1, 60 * 24 * 366)
        v.require_int(milli_kwh, "interval milli-kWh", 0, 10**15)
        total_milli += milli_kwh
        peak_milli_kw = max(peak_milli_kw, ec.ceil_div(milli_kwh * 60, minutes))
        pieces = _split_interval(start, minutes, bands)
        shares = ec.largest_remainder(milli_kwh, [span for _, span in pieces])
        for (band, _), share in zip(pieces, shares, strict=True):
            entry = per_band.setdefault(
                str(band["name"]),
                {"millicents_per_kwh": int(band["millicents_per_kwh"]), "milli_kwh": 0},
            )
            entry["milli_kwh"] += share
    lines: list[dict[str, Any]] = [
        {
            "band": name,
            **entry,
            "cost_cents": ec.energy_cost_cents(entry["milli_kwh"], entry["millicents_per_kwh"]),
        }
        for name, entry in sorted(per_band.items())
    ]
    energy_cents = sum(int(line["cost_cents"]) for line in lines)
    demand_cents = ec.energy_cost_cents(peak_milli_kw, int(tariff["demand_millicents_per_kw"]))
    standing_cents = int(tariff["standing_cents_per_day"]) * days
    return {
        "tariff_code": tariff["code"],
        "consumption_milli_kwh": total_milli,
        "peak_milli_kw": peak_milli_kw,
        "energy_cents": energy_cents,
        "demand_cents": demand_cents,
        "standing_cents": standing_cents,
        "total_cents": energy_cents + demand_cents + standing_cents,
        "bands": lines,
    }


def meter_intervals(
    db: Database, meter_code: str, start: str, end: str
) -> list[tuple[datetime, int, int]]:
    """Consumption intervals from cumulative readings bracketing a window."""
    meter = get_meter(db, meter_code)
    start_at = v.naive_utc(v.parse_moment(start, "window start"))
    end_at = v.naive_utc(v.parse_moment(end, "window end"))
    if end_at <= start_at:
        raise ValidationError("window end must be after window start")
    rows = db.query(
        "SELECT read_at, cumulative_milli FROM meter_readings WHERE meter_id = ?"
        " AND read_at <= ? ORDER BY read_at",
        (meter["id"], end_at.isoformat()),
    )
    points = [
        (v.naive_utc(datetime.fromisoformat(str(r["read_at"]))), int(r["cumulative_milli"]))
        for r in rows
    ]
    opening = [p for p in points if p[0] <= start_at]
    inside = [p for p in points if start_at < p[0] <= end_at]
    if not opening or not inside:
        raise NotFoundError(f"meter {meter_code} lacks readings bracketing the window")
    chain = [opening[-1], *inside]
    intervals: list[tuple[datetime, int, int]] = []
    for (t0, c0), (t1, c1) in pairwise(chain):
        minutes = int((t1 - t0).total_seconds()) // 60
        if minutes < 1:
            raise ConflictError(f"meter {meter_code} readings under a minute apart at {t1}")
        if c1 < c0:
            raise ConflictError(f"meter {meter_code} reading goes backwards at {t1}")
        intervals.append((t0, minutes, c1 - c0))
    return intervals


@mutation
def compare_tariffs(
    db: Database,
    actor: str,
    code: str,
    meter_code: str,
    tariff_a: str,
    tariff_b: str,
    start: str,
    end: str,
) -> Row:
    """Bill historical meter intervals under two tariffs and persist it."""
    meter = get_meter(db, meter_code)
    tariffs = [get_tariff(db, tariff_a), get_tariff(db, tariff_b)]
    for tariff in tariffs:
        if tariff["kind"] != meter["kind"]:
            raise ConflictError(
                f"tariff {tariff['code']} is {tariff['kind']},"
                f" meter {meter_code} is {meter['kind']}"
            )
    intervals = meter_intervals(db, meter_code, start, end)
    days = (
        v.parse_moment(end, "window end").date() - v.parse_moment(start, "window start").date()
    ).days + 1
    bills = [bill_intervals(t, tariff_bands(db, int(t["id"])), intervals, days) for t in tariffs]
    cheaper = tariff_a if bills[0]["total_cents"] <= bills[1]["total_cents"] else tariff_b
    row_id = ec.insert_coded(
        db,
        "tariff_comparisons",
        "tariff comparison",
        {
            "code": code,
            "meter_id": meter["id"],
            "tariff_a_id": tariffs[0]["id"],
            "tariff_b_id": tariffs[1]["id"],
            "period_start": start,
            "period_end": end,
            "consumption_milli_kwh": bills[0]["consumption_milli_kwh"],
            "peak_milli_kw": bills[0]["peak_milli_kw"],
            "cost_a_cents": bills[0]["total_cents"],
            "cost_b_cents": bills[1]["total_cents"],
            "cheaper_code": cheaper,
            "savings_cents": abs(int(bills[0]["total_cents"]) - int(bills[1]["total_cents"])),
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    ec.audit(
        db,
        actor,
        "tariff.compare",
        "tariff_comparison",
        row_id,
        {"meter": meter_code, "cheaper": cheaper},
    )
    result = get_comparison(db, code)
    result["bill_a"], result["bill_b"] = bills
    return result


def get_comparison(db: Database, code: str) -> Row:
    return ec.get_coded(
        db,
        "SELECT c.*, m.code AS meter_code, a.code AS tariff_a_code,"
        " b.code AS tariff_b_code FROM tariff_comparisons c"
        " JOIN meters m ON m.id = c.meter_id"
        " JOIN energy_tariffs a ON a.id = c.tariff_a_id"
        " JOIN energy_tariffs b ON b.id = c.tariff_b_id WHERE c.code = ?",
        code,
        "tariff comparison",
    )


def list_comparisons(db: Database, limit: int = 500) -> list[Row]:
    return ec.list_rows(db, "tariff_comparisons", limit, None, ())


def cheapest_window(
    db: Database, tariff_code: str, weekday: int, duration_minutes: int, power_milli_kw: int
) -> dict[str, Any]:
    """Cheapest contiguous start for a constant-power block on a weekday.

    Sliding window over per-minute prices; ties break to the earliest
    start so the answer is stable. Demand charge is excluded -- one
    block's contribution to peak depends on everything else running.
    """
    v.require_int(weekday, "weekday", 0, 6)
    v.require_int(duration_minutes, "duration minutes", 1, ec.MINUTES_PER_DAY)
    v.require_int(power_milli_kw, "power (milli-kW)", 1, 10**9)
    tariff = get_tariff(db, tariff_code)
    prices = minute_prices(tariff_bands(db, int(tariff["id"])), weekday)
    window = sum(prices[:duration_minutes])
    best_start, best_sum = 0, window
    for start in range(1, ec.MINUTES_PER_DAY - duration_minutes + 1):
        window += prices[start + duration_minutes - 1] - prices[start - 1]
        if window < best_sum:
            best_start, best_sum = start, window
    numerator = power_milli_kw * best_sum
    return {
        "tariff_code": tariff_code,
        "weekday": ec.WEEKDAY_NAMES[weekday],
        "start": ec.clock(best_start),
        "end": ec.clock(best_start + duration_minutes),
        "start_minute": best_start,
        "duration_minutes": duration_minutes,
        "energy_milli_kwh": ec.power_energy_milli_kwh(power_milli_kw, duration_minutes),
        "cost_cents": ec.round_div(numerator, 60_000_000),
        "average_millicents_per_kwh": ec.round_div(best_sum, duration_minutes),
    }


def bill_with_ratchet(
    tariff: Row,
    bands: list[Row],
    intervals: list[tuple[datetime, int, int]],
    days: int,
    prior_peak_milli_kw: int,
    ratchet_bps: int,
) -> dict[str, Any]:
    """Bill plus a demand ratchet: billed demand floors at a fraction
    of the highest peak in the lookback window (a common contract
    clause that makes one bad quarter expensive for a year)."""
    ec.require_bps(ratchet_bps, "ratchet (bps)")
    v.require_int(prior_peak_milli_kw, "prior peak (milli-kW)", 0, 10**9)
    bill = bill_intervals(tariff, bands, intervals, days)
    floor_peak = ec.bps_of(prior_peak_milli_kw, ratchet_bps)
    billed_peak = max(int(bill["peak_milli_kw"]), floor_peak)
    demand = ec.energy_cost_cents(billed_peak, int(tariff["demand_millicents_per_kw"]))
    bill.update(
        {
            "ratchet_floor_milli_kw": floor_peak,
            "billed_peak_milli_kw": billed_peak,
            "demand_cents": demand,
            "total_cents": int(bill["energy_cents"]) + demand + int(bill["standing_cents"]),
        }
    )
    return bill


def bill_meter(
    db: Database, meter_code: str, tariff_code: str, start: str, end: str
) -> dict[str, Any]:
    """Bill one meter's historical window under one tariff, unpersisted."""
    meter = get_meter(db, meter_code)
    tariff = get_tariff(db, tariff_code)
    if tariff["kind"] != meter["kind"]:
        raise ConflictError(
            f"tariff {tariff_code} is {tariff['kind']}, meter {meter_code} is {meter['kind']}"
        )
    intervals = meter_intervals(db, meter_code, start, end)
    days = (
        v.parse_moment(end, "window end").date() - v.parse_moment(start, "window start").date()
    ).days + 1
    bill = bill_intervals(tariff, tariff_bands(db, int(tariff["id"])), intervals, days)
    bill.update(
        {
            "meter_code": meter_code,
            "period_start": start,
            "period_end": end,
            "intervals": len(intervals),
        }
    )
    return bill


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


def escalated_bill(
    tariff: Row,
    bands: list[Row],
    intervals: list[tuple[datetime, int, int]],
    days: int,
    escalation_bps: int,
) -> dict[str, Any]:
    """Bill under a uniform price escalation (renewal scenario).

    Band prices, demand and standing charges all scale by the same
    basis points, rounded per component, so a renewal quote can be
    compared against today's tariff on identical consumption.
    """
    ec.require_bps(escalation_bps, "escalation (bps)", 100000)
    factor = 10000 + escalation_bps
    scaled_tariff = dict(tariff)
    scaled_tariff["demand_millicents_per_kw"] = ec.round_div(
        int(tariff["demand_millicents_per_kw"]) * factor, 10000
    )
    scaled_tariff["standing_cents_per_day"] = ec.round_div(
        int(tariff["standing_cents_per_day"]) * factor, 10000
    )
    scaled_bands = []
    for band in bands:
        copy = dict(band)
        copy["millicents_per_kwh"] = ec.round_div(int(band["millicents_per_kwh"]) * factor, 10000)
        scaled_bands.append(copy)
    bill = bill_intervals(scaled_tariff, scaled_bands, intervals, days)
    bill["escalation_bps"] = escalation_bps
    return bill


def average_price_millicents(bill: dict[str, Any]) -> int:
    """All-in average price of a bill, millicents per kWh consumed."""
    consumption = int(bill["consumption_milli_kwh"])
    if consumption <= 0:
        raise ValidationError("average price needs positive consumption")
    return ec.round_div(int(bill["total_cents"]) * 1_000_000, consumption)
