"""Peak plans for intake and finals weeks.

The weeks that break a campus laundry are known a year ahead:
arrival, when every bed is made and every cohort is fitted, and
finals, when departure waves collide with kit returns. A peak plan
reads one institution over an explicit window -- bounded to a
quarter, because a longer window is a term, not a peak -- and
states what the window demands: changeover beds and the worst
single day's crew load, fitting seats booked against capacity,
fixtures needing kit, and the linen sets the waves will turn. The
peak day is computed day by day from overlapping waves rather
than averaged, because crews are staffed for the worst day, not
the mean one. ``ready`` is false exactly when the peak day asks
more of the crew than the institution has, fittings are booked
beyond the seats the window offers, or fixtures in the window
need more kit sets than their teams hold; everything else is workload,
not unreadiness. Nothing is stored: a plan is a reading of the
calendar as it stands, recomputed whenever it is asked for.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.campus_common import MAX_PEAK_DAYS, WAVE_KINDS, require_date_order
from linenloop.campus_institutions import get_institution
from linenloop.db import Database, Row
from linenloop.errors import ValidationError


def _daily_loads(waves: list[Row], starts: date, ends: date) -> list[Row]:
    """Every window day's summed crew load, in date order.

    Each wave commits its daily load on every day it spans; days
    outside the window do not count, so a wave straddling the
    window edge loads only the days inside it. The full series is
    returned beside the peak because a crew rostered for one bad
    day and idle for six is a different plan from a crew stretched
    across the whole window, and only the series shows which.
    """
    series: list[Row] = []
    day = starts
    while day <= ends:
        load = sum(
            int(wave["daily_load_beds"])
            for wave in waves
            if str(wave["starts_on"]) <= day.isoformat() <= str(wave["ends_on"])
        )
        series.append({"date": day.isoformat(), "load_beds": load})
        day += timedelta(days=1)
    return series


def _beds_by_kind(waves: list[Row]) -> dict[str, int]:
    """Wave beds split by kind, every kind stated even at zero.

    Arrival beds are made, departure beds are stripped and midterm
    beds are changed in place; the laundry load differs by kind, so
    a single wave-bed total would hide which work the peak holds.
    """
    beds = {kind: 0 for kind in WAVE_KINDS}
    for wave in waves:
        beds[str(wave["kind"])] += int(wave["beds"])
    return beds


def peak_plan(db: Database, institution_code: str, starts_on: str, ends_on: str) -> Row:
    """What one institution's peak window demands, and if it is ready."""
    institution = get_institution(db, institution_code)
    starts = v.parse_date(starts_on, "peak start date")
    ends = v.parse_date(ends_on, "peak end date")
    require_date_order(starts, ends, "peak start date", "peak end date")
    if (ends - starts).days + 1 > MAX_PEAK_DAYS:
        raise ValidationError(f"peak window {starts_on} to {ends_on} exceeds {MAX_PEAK_DAYS} days")
    waves = db.query(
        "SELECT w.code, w.kind, w.starts_on, w.ends_on, w.beds,"
        " w.daily_load_beds, w.status, h.code AS hall_code"
        " FROM campus_waves w JOIN campus_terms t ON t.id = w.term_id"
        " JOIN campus_halls h ON h.id = w.hall_id"
        " WHERE t.institution_id = ? AND w.status IN ('planned', 'confirmed')"
        " AND w.starts_on <= ? AND w.ends_on >= ?"
        " ORDER BY w.starts_on, w.code",
        (institution["id"], ends.isoformat(), starts.isoformat()),
    )
    series = _daily_loads(waves, starts, ends)
    peak = max(series, key=lambda row: int(row["load_beds"]))
    peak_load, peak_day = int(peak["load_beds"]), str(peak["date"])
    crew = int(institution["crew_beds_per_day"])
    fittings = db.query_one(
        "SELECT COUNT(*) AS sessions,"
        " COALESCE(SUM(capacity), 0) AS capacity,"
        " COALESCE(SUM(booked), 0) AS booked"
        " FROM campus_fittings WHERE institution_id = ?"
        " AND status = 'scheduled' AND session_on BETWEEN ? AND ?",
        (institution["id"], starts.isoformat(), ends.isoformat()),
    )
    fixtures = db.query_one(
        "SELECT COUNT(*) AS fixtures,"
        " COALESCE(SUM(f.kits_needed), 0) AS kits_needed"
        " FROM campus_fixtures f JOIN campus_teams t ON t.id = f.team_id"
        " WHERE t.institution_id = ? AND f.status IN ('scheduled', 'issued')"
        " AND f.fixture_on BETWEEN ? AND ?",
        (institution["id"], starts.isoformat(), ends.isoformat()),
    )
    # Kit demanded inside the window against stock each team holds:
    # a fixture list that needs more sets than exist is a restock
    # order waiting to be placed, and the peak plan is where the
    # operator should meet it rather than on match morning.
    kit_rows = db.query(
        "SELECT t.code AS team_code, t.kit_sets,"
        " COALESCE(SUM(f.kits_needed), 0) AS kits_needed"
        " FROM campus_teams t"
        " LEFT JOIN campus_fixtures f ON f.team_id = t.id"
        "   AND f.status IN ('scheduled', 'issued')"
        "   AND f.fixture_on BETWEEN ? AND ?"
        " WHERE t.institution_id = ? AND t.status = 'active'"
        " GROUP BY t.id ORDER BY t.code",
        (starts.isoformat(), ends.isoformat(), institution["id"]),
    )
    kit_shortfalls = [
        {
            "team_code": row["team_code"],
            "kit_sets": int(row["kit_sets"]),
            "kits_needed": int(row["kits_needed"]),
            "shortfall": int(row["kits_needed"]) - int(row["kit_sets"]),
        }
        for row in kit_rows
        if int(row["kits_needed"]) > int(row["kit_sets"])
    ]
    fitting_capacity = int(fittings["capacity"]) if fittings else 0
    fitting_booked = int(fittings["booked"]) if fittings else 0
    crew_shortfall = max(0, peak_load - crew)
    return {
        "institution_code": institution_code,
        "starts_on": starts.isoformat(),
        "ends_on": ends.isoformat(),
        "days": (ends - starts).days + 1,
        "waves": waves,
        "wave_count": len(waves),
        "wave_beds": sum(int(wave["beds"]) for wave in waves),
        "unconfirmed_waves": sum(1 for wave in waves if wave["status"] == "planned"),
        "beds_by_kind": _beds_by_kind(waves),
        "daily_loads": series,
        "crew_utilisation_bps": ratio_bps(peak_load, crew),
        "peak_day": peak_day,
        "peak_daily_load_beds": peak_load,
        "crew_beds_per_day": crew,
        "crew_shortfall_beds": crew_shortfall,
        "fitting_sessions": int(fittings["sessions"]) if fittings else 0,
        "fitting_capacity": fitting_capacity,
        "fitting_booked": fitting_booked,
        "fitting_seats_left": fitting_capacity - fitting_booked,
        "fixtures": int(fixtures["fixtures"]) if fixtures else 0,
        "kits_needed": int(fixtures["kits_needed"]) if fixtures else 0,
        "kit_shortfalls": kit_shortfalls,
        "ready": crew_shortfall == 0 and fitting_booked <= fitting_capacity and not kit_shortfalls,
    }
