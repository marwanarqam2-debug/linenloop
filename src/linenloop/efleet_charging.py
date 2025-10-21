"""Metered charging sessions.

A session records
meter readings, never a typed-in energy: energy is the meter
delta, cost and carbon are one exact division each from the
tariff in force at the start minute, and a session whose implied
average power exceeds what vehicle and charger allow is refused
as a metering error, not recorded as fact.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.arithmetic import round_div
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    carbon_grams,
    charge_minutes,
    energy_cost_cents,
    minutes_between,
    moment,
    moment_out,
    require_bps,
    require_wh,
    stamp,
    window_contains,
)
from linenloop.efleet_registry import (
    effective_power_w,
    require_active_charger,
    require_active_ev,
)
from linenloop.efleet_tariffs import get_tariff, tariff_at, tariff_window
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

SESSION_STATUSES = ("completed", "void")
_SESSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "completed": ("void",),
    "void": (),
}
_SESSION_SELECT = (
    "SELECT x.*, e.code AS ev_code, c.code AS charger_code,"
    " t.code AS tariff_code FROM efleet_sessions x"
    " JOIN efleet_evs e ON e.id = x.ev_id"
    " JOIN efleet_chargers c ON c.id = x.charger_id"
    " JOIN efleet_tariffs t ON t.id = x.tariff_id"
)


def _resolve_tariff(db: Database, tariff_code: str, started: datetime) -> Row:
    if not tariff_code.strip():
        return tariff_at(db, started)
    tariff = get_tariff(db, tariff_code)
    if str(tariff["status"]) != "active":
        raise ConflictError(f"tariff {tariff_code} is {tariff['status']}, not active")
    minute = started.hour * 60 + started.minute
    if not window_contains(*tariff_window(tariff), minute):
        raise ValidationError(
            f"tariff {tariff_code} window {tariff['window_start']}-"
            f"{tariff['window_end']} does not cover session start"
            f" {moment_out(started)}"
        )
    return tariff


@mutation
def record_session(
    db: Database,
    actor: str,
    code: str,
    ev_code: str,
    charger_code: str,
    started_at: str,
    ended_at: str,
    meter_start_wh: int,
    meter_end_wh: int,
    start_soc_bps: int,
    end_soc_bps: int,
    *,
    tariff_code: str = "",
) -> Row:
    code = v.require_code(code, "session code")
    ev = require_active_ev(db, ev_code)
    charger = require_active_charger(db, charger_code)
    if str(ev["connector"]) != str(charger["connector"]):
        raise ConflictError(
            f"ev {ev_code} connector {ev['connector']} does not match"
            f" charger {charger_code} connector {charger['connector']}"
        )
    started = moment(started_at, "started at")
    ended = moment(ended_at, "ended at")
    minutes = minutes_between(started, ended, "session")
    meter_start = require_wh(meter_start_wh, "meter start wh")
    meter_end = require_wh(meter_end_wh, "meter end wh")
    energy = meter_end - meter_start
    if energy <= 0:
        raise ValidationError(f"meter end wh {meter_end} must exceed meter start wh {meter_start}")
    if energy > int(ev["battery_wh"]):
        raise ValidationError(f"session energy {energy} wh exceeds battery {ev['battery_wh']} wh")
    power = effective_power_w(ev, charger)
    if energy * 60 > power * minutes:
        raise ValidationError(
            f"session energy {energy} wh in {minutes} minutes exceeds"
            f" the {power} w vehicle/charger limit"
        )
    start_soc = require_bps(start_soc_bps, "start soc bps")
    end_soc = require_bps(end_soc_bps, "end soc bps")
    if end_soc < start_soc:
        raise ValidationError("end soc bps must not be below start soc bps")
    tariff = _resolve_tariff(db, tariff_code, started)
    create_coded(
        db,
        actor,
        "efleet_sessions",
        "efleet_session",
        "session",
        {
            "code": code,
            "ev_id": int(ev["id"]),
            "charger_id": int(charger["id"]),
            "tariff_id": int(tariff["id"]),
            "started_at": moment_out(started),
            "ended_at": moment_out(ended),
            "meter_start_wh": meter_start,
            "meter_end_wh": meter_end,
            "energy_wh": energy,
            "cost_cents": energy_cost_cents(energy, int(tariff["cents_per_kwh"])),
            "carbon_g": carbon_grams(energy, int(tariff["carbon_g_per_kwh"])),
            "start_soc_bps": start_soc,
            "end_soc_bps": end_soc,
            "status": "completed",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE efleet_evs SET current_soc_bps = ? WHERE id = ?",
        (end_soc, int(ev["id"])),
    )
    return get_session(db, code)


def get_session(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SESSION_SELECT, code, "session")


def list_sessions(
    db: Database,
    ev_code: str | None = None,
    charger_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SESSION_STATUSES)
    return list_select(
        db,
        _SESSION_SELECT,
        "x.started_at, x.code",
        limit,
        ("e.code", ev_code or None),
        ("c.code", charger_code or None),
        ("x.status", cleaned),
    )


@mutation
def void_session(db: Database, actor: str, code: str) -> Row:
    session = get_session(db, code)
    move_status(
        db,
        actor,
        "efleet_sessions",
        "efleet_session",
        "session",
        session,
        "void",
        _SESSION_TRANSITIONS,
    )
    return get_session(db, code)


def quote_charge(db: Database, ev_code: str, charger_code: str, energy_wh: int, at: str) -> Row:
    """Price a hypothetical charge at the tariff in force at ``at``."""
    ev = require_active_ev(db, ev_code)
    charger = require_active_charger(db, charger_code)
    energy = require_wh(energy_wh, "energy wh", 1)
    when = moment(at, "at")
    tariff = tariff_at(db, when)
    compatible = str(ev["connector"]) == str(charger["connector"])
    power = effective_power_w(ev, charger) if compatible else 0
    return {
        "ev_code": ev_code,
        "charger_code": charger_code,
        "tariff_code": str(tariff["code"]),
        "energy_wh": energy,
        "cost_cents": energy_cost_cents(energy, int(tariff["cents_per_kwh"])),
        "carbon_g": carbon_grams(energy, int(tariff["carbon_g_per_kwh"])),
        "compatible": compatible,
        "effective_power_w": power,
        "minutes_needed": charge_minutes(energy, power) if power else 0,
    }


def charging_report(db: Database, period_start: str, period_end: str) -> Row:
    """Completed-session energy, cost and carbon for a period."""
    start, end = v.parse_period(period_start, period_end)
    row = (
        db.query_one(
            "SELECT COUNT(*) AS sessions, COALESCE(SUM(energy_wh), 0) AS energy_wh,"
            " COALESCE(SUM(cost_cents), 0) AS cost_cents,"
            " COALESCE(SUM(carbon_g), 0) AS carbon_g FROM efleet_sessions"
            " WHERE status = 'completed' AND substr(started_at, 1, 10) BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
        or {}
    )
    energy = int(row.get("energy_wh") or 0)
    cost = int(row.get("cost_cents") or 0)
    by_charger = db.query(
        "SELECT c.code AS charger_code, COUNT(*) AS sessions,"
        " SUM(s.energy_wh) AS energy_wh, SUM(s.cost_cents) AS cost_cents,"
        " SUM(s.carbon_g) AS carbon_g FROM efleet_sessions s"
        " JOIN efleet_chargers c ON c.id = s.charger_id"
        " WHERE s.status = 'completed'"
        " AND substr(s.started_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY c.code ORDER BY c.code",
        (start.isoformat(), end.isoformat()),
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "sessions": int(row.get("sessions") or 0),
        "energy_wh": energy,
        "cost_cents": cost,
        "carbon_g": int(row.get("carbon_g") or 0),
        "avg_cents_per_kwh": round_div(cost * 1000, energy) if energy else 0,
        "by_charger": by_charger,
    }
