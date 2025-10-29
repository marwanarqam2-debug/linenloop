"""Battery health and degradation tracking.

A check measures the pack's remaining capacity in watt-hours at
an odometer reading; state of health is that capacity in basis
points of nameplate, derived on write so it cannot disagree with
its inputs. One check per EV per day. A pack under 80% health is
flagged on the check itself. The report compares first and
latest checks: health lost, watt-hours lost, and the loss rate
per 10,000 km as one exact division, so a fleet manager can see
which packs are ageing faster than their mileage explains.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import round_div
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    ratio_bps,
    require_count,
    require_metres,
    require_wh,
    stamp,
)
from linenloop.efleet_registry import get_ev
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select

CHECK_STATUSES = ("recorded", "flagged")
REPLACE_SOH_BPS = 8000
WATCH_SOH_BPS = 9000
_SELECT = (
    "SELECT x.*, e.code AS ev_code FROM efleet_battery_checks x JOIN efleet_evs e ON e.id = x.ev_id"
)


def health_band(soh_bps: int) -> str:
    if soh_bps < REPLACE_SOH_BPS:
        return "replace"
    if soh_bps < WATCH_SOH_BPS:
        return "watch"
    return "good"


@mutation
def record_check(
    db: Database,
    actor: str,
    code: str,
    ev_code: str,
    checked_on: str,
    odometer_m: int,
    capacity_wh: int,
    *,
    cycles: int = 0,
    note: str = "",
) -> Row:
    code = v.require_code(code, "battery check code")
    ev = get_ev(db, ev_code)
    day = v.parse_date(checked_on, "checked on").isoformat()
    capacity = require_wh(capacity_wh, "capacity wh", 1)
    if capacity > int(ev["battery_wh"]):
        raise ValidationError(
            f"capacity wh {capacity} exceeds nameplate {ev['battery_wh']} wh for ev {ev_code}"
        )
    existing = db.query_one(
        "SELECT code FROM efleet_battery_checks WHERE ev_id = ? AND checked_on = ?",
        (int(ev["id"]), day),
    )
    if existing:
        raise ConflictError(f"ev {ev_code} already has battery check {existing['code']} on {day}")
    soh = ratio_bps(capacity, int(ev["battery_wh"]))
    create_coded(
        db,
        actor,
        "efleet_battery_checks",
        "efleet_battery_check",
        "battery check",
        {
            "code": code,
            "ev_id": int(ev["id"]),
            "checked_on": day,
            "odometer_m": require_metres(odometer_m, "odometer m"),
            "capacity_wh": capacity,
            "soh_bps": soh,
            "cycles": require_count(cycles, "cycles", 0, 100000),
            "note": v.optional_text(note, "note"),
            "status": "flagged" if soh < REPLACE_SOH_BPS else "recorded",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_check(db, code)


def get_check(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "battery check")


def list_checks(
    db: Database,
    ev_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHECK_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.checked_on, x.code",
        limit,
        ("e.code", ev_code or None),
        ("x.status", cleaned),
    )


def battery_report(db: Database, ev_code: str) -> Row:
    """First-vs-latest degradation for one EV."""
    get_ev(db, ev_code)
    checks = list_checks(db, ev_code=ev_code, limit=10000)
    if not checks:
        return {
            "ev_code": ev_code,
            "checks": 0,
            "latest_soh_bps": 0,
            "health_band": "unknown",
            "degradation_bps": 0,
            "capacity_lost_wh": 0,
            "distance_m": 0,
            "degradation_bps_per_10000km": 0,
            "cycles": 0,
            "flagged": False,
        }
    first, latest = checks[0], checks[-1]
    degradation = int(first["soh_bps"]) - int(latest["soh_bps"])
    distance = int(latest["odometer_m"]) - int(first["odometer_m"])
    return {
        "ev_code": ev_code,
        "checks": len(checks),
        "first_checked_on": str(first["checked_on"]),
        "latest_checked_on": str(latest["checked_on"]),
        "latest_soh_bps": int(latest["soh_bps"]),
        "health_band": health_band(int(latest["soh_bps"])),
        "degradation_bps": degradation,
        "capacity_lost_wh": int(first["capacity_wh"]) - int(latest["capacity_wh"]),
        "distance_m": distance,
        "degradation_bps_per_10000km": (
            round_div(degradation * 10_000_000, distance) if distance > 0 else 0
        ),
        "cycles": int(latest["cycles"]),
        "flagged": int(latest["soh_bps"]) < REPLACE_SOH_BPS,
    }


def fleet_battery_report(db: Database, limit: int = 500) -> Row:
    """Latest health per EV in one query, banded for triage."""
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT e.code AS ev_code, e.vehicle_code, x.checked_on,"
        " x.capacity_wh, x.soh_bps, x.odometer_m, x.cycles"
        " FROM efleet_evs e JOIN efleet_battery_checks x ON x.ev_id = e.id"
        " WHERE x.id = (SELECT y.id FROM efleet_battery_checks y"
        "  WHERE y.ev_id = e.id ORDER BY y.checked_on DESC, y.id DESC LIMIT 1)"
        " ORDER BY x.soh_bps, e.code LIMIT ?",
        (limit,),
    )
    for row in rows:
        row["health_band"] = health_band(int(row["soh_bps"]))
    bands = {"good": 0, "watch": 0, "replace": 0}
    for row in rows:
        bands[str(row["health_band"])] += 1
    return {
        "evs_checked": len(rows),
        "good": bands["good"],
        "watch": bands["watch"],
        "replace": bands["replace"],
        "rows": rows,
        "flagged": bands["replace"] > 0,
    }
