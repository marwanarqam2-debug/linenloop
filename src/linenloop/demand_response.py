"""Demand response: curtailment events and performance settlement.

A grid operator calls an event; the plant commits to shed a stated
kW for the window. Settlement compares actual consumption against a
baseline -- either operator-supplied or the mean of the same clock
window on prior days from cumulative meter readings -- and pays the
incentive on curtailed energy up to the commitment, charging the
penalty rate on any shortfall. Net can be negative: under-delivery
is a payable, recorded as such rather than floored at zero. Events
move scheduled -> notified -> active -> settled (or cancelled
before activation); settlement is the only writer of money fields.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.records import optional_where
from linenloop.tariff_billing import meter_intervals
from linenloop.telemetry import get_meter

STATUSES = ("scheduled", "notified", "active", "settled", "cancelled")
TRANSITIONS = {
    "scheduled": ("notified", "cancelled"),
    "notified": ("active", "cancelled"),
    "active": (),
    "settled": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT e.*, p.code AS plant_code, m.code AS meter_code FROM dr_events e"
    " LEFT JOIN plants p ON p.id = e.plant_id LEFT JOIN meters m ON m.id = e.meter_id"
)


def settlement(
    committed_milli_kw: int,
    minutes: int,
    baseline_milli_kwh: int,
    actual_milli_kwh: int,
    incentive_millicents: int,
    penalty_millicents: int,
) -> dict[str, int]:
    """Pure settlement arithmetic for one event window."""
    v.require_int(committed_milli_kw, "committed load (milli-kW)", 1, 10**9)
    v.require_int(minutes, "event minutes", 1, 60 * 24 * 7)
    v.require_int(baseline_milli_kwh, "baseline (milli-kWh)", 0, 10**15)
    v.require_int(actual_milli_kwh, "actual (milli-kWh)", 0, 10**15)
    v.require_int(incentive_millicents, "incentive (millicents/kWh)", 0, 10**9)
    v.require_int(penalty_millicents, "penalty (millicents/kWh)", 0, 10**9)
    committed_energy = ec.power_energy_milli_kwh(committed_milli_kw, minutes)
    curtailed = max(0, baseline_milli_kwh - actual_milli_kwh)
    paid = min(curtailed, committed_energy)
    shortfall = max(0, committed_energy - curtailed)
    incentive = ec.energy_cost_cents(paid, incentive_millicents)
    penalty = ec.energy_cost_cents(shortfall, penalty_millicents)
    return {
        "committed_milli_kwh": committed_energy,
        "curtailed_milli_kwh": curtailed,
        "paid_milli_kwh": paid,
        "shortfall_milli_kwh": shortfall,
        "performance_bps": (curtailed * 10000 // committed_energy if committed_energy else 0),
        "incentive_cents": incentive,
        "penalty_cents": penalty,
        "net_cents": incentive - penalty,
    }


def baseline_from_meter(
    db: Database, meter_code: str, start: str, end: str, prior_days: int = 7, minimum_days: int = 3
) -> dict[str, Any]:
    """Mean same-window consumption over prior days, from meter deltas.

    Days without bracketing readings are skipped and counted, never
    treated as zero-consumption days; too few usable days refuses.
    """
    v.require_int(prior_days, "baseline days", 1, 60)
    v.require_int(minimum_days, "minimum baseline days", 1, prior_days)
    start_at, end_at = v.parse_moment(start, "window start"), v.parse_moment(end, "window end")
    daily: list[int] = []
    for offset in range(1, prior_days + 1):
        day_start = (start_at - timedelta(days=offset)).isoformat(timespec="minutes")
        day_end = (end_at - timedelta(days=offset)).isoformat(timespec="minutes")
        try:
            intervals = meter_intervals(db, meter_code, day_start, day_end)
        except NotFoundError:
            continue
        daily.append(sum(milli for _, _, milli in intervals))
    if len(daily) < minimum_days:
        raise NotFoundError(
            f"meter {meter_code} has {len(daily)} usable baseline day(s), needs {minimum_days}"
        )
    return {
        "baseline_milli_kwh": arithmetic.round_div(sum(daily), len(daily)),
        "days_used": len(daily),
        "daily_milli_kwh": daily,
    }


@mutation
def create_event(
    db: Database,
    actor: str,
    code: str,
    window_start: str,
    window_end: str,
    committed_milli_kw: int,
    incentive_millicents_per_kwh: int,
    penalty_millicents_per_kwh: int,
    plant_code: str | None = None,
    meter_code: str | None = None,
) -> Row:
    start = v.parse_moment(window_start, "window start")
    end = v.parse_moment(window_end, "window end")
    if end <= start:
        raise ValidationError("window end must be after window start")
    minutes = int((end - start).total_seconds()) // 60
    settlement(
        committed_milli_kw, minutes, 0, 0, incentive_millicents_per_kwh, penalty_millicents_per_kwh
    )  # range-checks the money inputs
    meter_id = int(get_meter(db, meter_code)["id"]) if meter_code else None
    row_id = ec.insert_coded(
        db,
        "dr_events",
        "demand response event",
        {
            "code": code,
            "plant_id": ec.plant_id_for(db, plant_code),
            "meter_id": meter_id,
            "window_start": start.isoformat(timespec="minutes"),
            "window_end": end.isoformat(timespec="minutes"),
            "committed_milli_kw": committed_milli_kw,
            "incentive_millicents_per_kwh": incentive_millicents_per_kwh,
            "penalty_millicents_per_kwh": penalty_millicents_per_kwh,
            "status": "scheduled",
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    ec.audit(
        db,
        actor,
        "dr.create",
        "dr_event",
        row_id,
        {"code": code, "committed_milli_kw": committed_milli_kw},
    )
    return get_event(db, code)


def get_event(db: Database, code: str) -> Row:
    return ec.get_coded(db, _SELECT + " WHERE e.code = ?", code, "demand response event")


def list_events(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    where, params = (" WHERE e.status = ?", (cleaned,)) if cleaned else ("", ())
    return db.query(f"{_SELECT}{where} ORDER BY e.window_start, e.code LIMIT ?", (*params, limit))


@mutation
def set_event_status(db: Database, actor: str, code: str, status: str) -> Row:
    event = get_event(db, code)
    ec.move_status(
        db, actor, "dr_events", "dr_event", "demand response event", event, status, TRANSITIONS
    )
    return get_event(db, code)


@mutation
def settle_event(
    db: Database,
    actor: str,
    code: str,
    baseline_milli_kwh: int | None = None,
    actual_milli_kwh: int | None = None,
    baseline_days: int = 7,
) -> Row:
    """Settle an active event from supplied or meter-derived quantities."""
    event = get_event(db, code)
    if event["status"] != "active":
        raise ConflictError(f"demand response event {code} is {event['status']}, not active")
    start, end = str(event["window_start"]), str(event["window_end"])
    minutes = int((v.parse_moment(end) - v.parse_moment(start)).total_seconds()) // 60
    if baseline_milli_kwh is None or actual_milli_kwh is None:
        if not event["meter_code"]:
            raise ValidationError("supply baseline and actual, or attach a meter to the event")
        if baseline_milli_kwh is None:
            baseline_milli_kwh = int(
                baseline_from_meter(db, str(event["meter_code"]), start, end, baseline_days)[
                    "baseline_milli_kwh"
                ]
            )
        if actual_milli_kwh is None:
            actual_milli_kwh = sum(
                milli for _, _, milli in meter_intervals(db, str(event["meter_code"]), start, end)
            )
    result = settlement(
        int(event["committed_milli_kw"]),
        minutes,
        baseline_milli_kwh,
        actual_milli_kwh,
        int(event["incentive_millicents_per_kwh"]),
        int(event["penalty_millicents_per_kwh"]),
    )
    db.execute(
        "UPDATE dr_events SET status = 'settled', baseline_milli_kwh = ?,"
        " actual_milli_kwh = ?, curtailed_milli_kwh = ?, performance_bps = ?,"
        " incentive_cents = ?, penalty_cents = ?, net_cents = ?, settled_at = ?"
        " WHERE id = ?",
        (
            baseline_milli_kwh,
            actual_milli_kwh,
            result["curtailed_milli_kwh"],
            result["performance_bps"],
            result["incentive_cents"],
            result["penalty_cents"],
            result["net_cents"],
            ec.stamp(),
            event["id"],
        ),
    )
    ec.audit(
        db,
        actor,
        "dr.settle",
        "dr_event",
        int(event["id"]),
        {
            "code": code,
            "net_cents": result["net_cents"],
            "performance_bps": result["performance_bps"],
        },
    )
    settled = get_event(db, code)
    settled.update(result)
    return settled


def event_report(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Settled-event totals over a period, by performance band."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT * FROM dr_events WHERE status = 'settled'"
        " AND substr(window_start, 1, 10) BETWEEN ? AND ? ORDER BY window_start",
        (start.isoformat(), end.isoformat()),
    )
    bands = {"full": 0, "partial": 0, "failed": 0}
    for row in rows:
        bps = int(row["performance_bps"] or 0)
        bands["full" if bps >= 10000 else "partial" if bps >= 5000 else "failed"] += 1
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "settled_events": len(rows),
        "bands": bands,
        "curtailed_milli_kwh": sum(int(r["curtailed_milli_kwh"] or 0) for r in rows),
        "incentive_cents": sum(int(r["incentive_cents"] or 0) for r in rows),
        "penalty_cents": sum(int(r["penalty_cents"] or 0) for r in rows),
        "net_cents": sum(int(r["net_cents"] or 0) for r in rows),
    }


def overlapping_events(
    db: Database, plant_code: str, window_start: str, window_end: str
) -> list[Row]:
    """Live events at a plant whose windows overlap a proposed one.

    Committing the same kW to two overlapping events double-sells the
    curtailment; callers check before creating.
    """
    start = v.parse_moment(window_start, "window start").isoformat(timespec="minutes")
    end = v.parse_moment(window_end, "window end").isoformat(timespec="minutes")
    return db.query(
        _SELECT + " WHERE p.code = ? AND e.status IN ('scheduled', 'notified',"
        " 'active') AND e.window_start < ? AND ? < e.window_end"
        " ORDER BY e.window_start",
        (plant_code, end, start),
    )


def committed_capacity(db: Database, plant_code: str | None = None) -> dict[str, Any]:
    """Committed kW across live events, optionally for one plant."""
    where, params = optional_where(("p.code", plant_code))
    joiner = " AND" if where else " WHERE"
    rows = db.query(
        "SELECT COALESCE(p.code, 'unassigned') AS plant_code,"  # noqa: S608
        " COUNT(*) AS events, SUM(e.committed_milli_kw) AS committed_milli_kw"
        " FROM dr_events e LEFT JOIN plants p ON p.id = e.plant_id"
        f"{where}{joiner} e.status IN ('scheduled', 'notified', 'active')"
        " GROUP BY p.code ORDER BY p.code",
        params,
    )
    return {
        "plants": rows,
        "total_committed_milli_kw": sum(int(row["committed_milli_kw"] or 0) for row in rows),
    }


def capped_baseline(baseline_milli_kwh: int, cap_milli_kwh: int) -> int:
    """Baseline capped at a contractual maximum (anti-gaming clause)."""
    v.require_int(cap_milli_kwh, "baseline cap (milli-kWh)", 0, 10**15)
    return min(baseline_milli_kwh, cap_milli_kwh)


def plant_performance(db: Database) -> list[Row]:
    """Settled performance aggregated by plant."""
    return db.query(
        "SELECT COALESCE(p.code, 'unassigned') AS plant_code, COUNT(*) AS settled_events,"
        " SUM(e.curtailed_milli_kwh) AS curtailed_milli_kwh,"
        " SUM(e.net_cents) AS net_cents,"
        " CAST(AVG(e.performance_bps) AS INTEGER) AS average_performance_bps"
        " FROM dr_events e LEFT JOIN plants p ON p.id = e.plant_id"
        " WHERE e.status = 'settled' GROUP BY p.code ORDER BY p.code"
    )


def adjusted_baseline(
    baseline_milli_kwh: int, pre_event_delta_milli_kwh: int, cap_bps: int = 2000
) -> int:
    """Same-day baseline adjustment, capped as a share of baseline.

    If the plant was already running hot before the event, the
    baseline adjusts up (or down) by the pre-event delta, but never
    by more than the cap -- the standard anti-gaming guard.
    """
    arithmetic.require_bps(cap_bps, "adjustment cap (bps)")
    cap = ec.bps_of(baseline_milli_kwh, cap_bps)
    adjustment = max(-cap, min(cap, pre_event_delta_milli_kwh))
    return max(0, baseline_milli_kwh + adjustment)
