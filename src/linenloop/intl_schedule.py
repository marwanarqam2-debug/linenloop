"""Exact UTC conversion of delivery windows, DST stated explicitly.

A normal local time converts with its true offset; an ambiguous
local time (the repeated hour when clocks go back) opens at its
first occurrence and closes at its second, so the window covers
both; a nonexistent local time (the skipped hour when clocks go
forward) maps to the transition instant itself, so a window wholly
inside the gap is empty and reported empty, never silently shifted
by an hour. Conflict detection compares one plant's windows in UTC
on a stated date, which is where cross-timezone overlaps appear.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from linenloop import validation as v
from linenloop.db import Database
from linenloop.intl_windows import get_window
from linenloop.plants import get_plant


def _classify(naive: datetime, zone: ZoneInfo) -> str:
    """``normal``, ``ambiguous`` or ``nonexistent`` for a wall time."""
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    roundtrip = first.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) == naive
    if not roundtrip:
        return "nonexistent"
    if first.utcoffset() != second.utcoffset():
        return "ambiguous"
    return "normal"


def _to_utc(naive: datetime, zone: ZoneInfo, *, is_end: bool) -> tuple[datetime, str]:
    """Exact UTC instant for a wall time, with its DST classification.

    Ambiguous opens fold=0 (earlier UTC) and closes fold=1 (later
    UTC). Nonexistent maps to the transition instant: the first
    valid wall time after the gap, converted -- found by stepping
    minute by minute, since transitions land on minute boundaries.
    """
    kind = _classify(naive, zone)
    if kind == "nonexistent":
        candidate = naive
        for _ in range(24 * 60):
            candidate += timedelta(minutes=1)
            if _classify(candidate, zone) != "nonexistent":
                break
        return candidate.replace(tzinfo=zone, fold=0).astimezone(timezone.utc), kind
    fold = 1 if (kind == "ambiguous" and is_end) else 0
    return naive.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc), kind


def convert_window(db: Database, code: str, on: str) -> dict[str, object]:
    """One window on one date as an exact UTC interval, DST stated."""
    window = get_window(db, code)
    when = v.parse_date(on, "window date")
    base: dict[str, object] = {
        "window_code": code,
        "plant_code": window["plant_code"],
        "country_code": window["country_code"],
        "timezone": window["timezone"],
        "on": when.isoformat(),
    }
    exception = db.query_one(
        "SELECT * FROM intl_schedule_exceptions WHERE window_id = ?"
        " AND on_date = ? AND status = 'active'",
        (window["id"], when.isoformat()),
    )
    if exception is not None and exception["kind"] == "closed":
        return {**base, "scheduled": False, "reason": f"closed: {exception['reason']}"}
    if exception is None and when.weekday() not in v.parse_weekdays(str(window["weekdays"])):
        return {**base, "scheduled": False, "reason": "weekday not in window"}
    start_text = str(exception["local_start"]) if exception else str(window["local_start"])
    end_text = str(exception["local_end"]) if exception else str(window["local_end"])
    zone = ZoneInfo(str(window["timezone"]))
    start_naive = datetime.combine(when, time.fromisoformat(start_text))
    end_naive = datetime.combine(when, time.fromisoformat(end_text))
    utc_start, start_kind = _to_utc(start_naive, zone, is_end=False)
    utc_end, end_kind = _to_utc(end_naive, zone, is_end=True)
    flags = [
        f"{label}_{kind}"
        for label, kind in (("start", start_kind), ("end", end_kind))
        if kind != "normal"
    ]
    duration = int((utc_end - utc_start).total_seconds()) // 60
    if duration <= 0:
        return {
            **base,
            "scheduled": False,
            "reason": "empty after DST adjustment",
            "local_start": start_text,
            "local_end": end_text,
            "dst_flags": flags,
        }
    offset = start_naive.replace(tzinfo=zone, fold=0).utcoffset()
    return {
        **base,
        "scheduled": True,
        "local_start": start_text,
        "local_end": end_text,
        "utc_start": utc_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "utc_end": utc_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_minutes": duration,
        "utc_offset_minutes": int(offset.total_seconds()) // 60 if offset else 0,
        "dst_flags": flags,
        "exception": str(exception["code"]) if exception else "",
    }


def window_conflicts(db: Database, plant_code: str, on: str) -> dict[str, object]:
    """UTC overlaps between one plant's windows on one date."""
    plant = get_plant(db, plant_code)
    when = v.parse_date(on, "conflict date")
    windows = db.query(
        "SELECT code FROM intl_delivery_windows WHERE plant_id = ?"
        " AND status = 'active' ORDER BY code",
        (plant["id"],),
    )
    converted = []
    for window in windows:
        result = convert_window(db, str(window["code"]), when.isoformat())
        if result["scheduled"]:
            converted.append(result)
    conflicts: list[dict[str, object]] = []
    for index, first in enumerate(converted):
        for second in converted[index + 1 :]:
            start = max(str(first["utc_start"]), str(second["utc_start"]))
            end = min(str(first["utc_end"]), str(second["utc_end"]))
            if start < end:
                overlap = (
                    int(
                        (
                            datetime.fromisoformat(end.replace("Z", "+00:00"))
                            - datetime.fromisoformat(start.replace("Z", "+00:00"))
                        ).total_seconds()
                    )
                    // 60
                )
                conflicts.append(
                    {
                        "first": first["window_code"],
                        "second": second["window_code"],
                        "overlap_start_utc": start,
                        "overlap_end_utc": end,
                        "overlap_minutes": overlap,
                    }
                )
    return {
        "plant_code": plant_code,
        "on": when.isoformat(),
        "windows_scheduled": len(converted),
        "conflicts": conflicts,
        "clear": not conflicts,
    }


def next_window(
    db: Database, code: str, from_date: str, horizon_days: int = 31
) -> dict[str, object]:
    """First scheduled occurrence of a window on/after a date.

    Searches day by day through the same conversion the operator
    sees, so exceptions and DST-empty days are skipped exactly as
    they would be reported. ``found`` is False when nothing is
    scheduled inside the horizon -- a stated bound, not a guess.
    """
    from datetime import timedelta as _timedelta

    first = v.parse_date(from_date, "from date")
    v.require_int(horizon_days, "horizon days", 1, 366)
    get_window(db, code)
    for offset in range(horizon_days):
        day = first + _timedelta(days=offset)
        result = convert_window(db, code, day.isoformat())
        if result["scheduled"]:
            return {**result, "found": True, "days_ahead": offset}
    return {
        "window_code": code,
        "found": False,
        "from_date": first.isoformat(),
        "horizon_days": horizon_days,
    }
