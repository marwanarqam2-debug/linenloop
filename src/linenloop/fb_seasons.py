"""Seasonal menu-change demand profiles.

A menu change moves demand twice: covers change (terrace season,
festive menus) and the mix changes (more napkins, fewer tablecloths
under a sharing menu). A season profile states both as basis-point
multipliers over a date range for one programme -- a covers
multiplier plus optional per-item multipliers -- and the forecast
applies them to the programme's par arithmetic exactly, ceiling
rounded per line. Active seasons for one programme may not
overlap: two multipliers on the same day is an argument, not a
forecast. This is restaurant menu seasonality, distinct from
hospitality room-occupancy seasons.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.fb_programmes import get_programme, programme_lines
from linenloop.foodbev_common import (
    active_item,
    ceil_div,
    fetch_programme,
    par_pieces,
    require_bps,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_by_status,
    list_child_rows,
    record_status_change,
)

SEASON_STATUSES = ("draft", "active", "ended")
MENU_STYLES = ("terrace", "festive", "sharing", "tasting", "brunch", "standard")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "ended"),
    "active": ("ended",),
    "ended": (),
}
_SELECT = (
    "SELECT s.*, p.code AS programme_code FROM fb_menu_seasons s"
    " JOIN fb_programmes p ON p.id = s.programme_id"
)


def _decorate(db: Database, row: Row) -> Row:
    row["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM fb_menu_season_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.season_id = ? ORDER BY i.code",
        (row["id"],),
    )
    return row


@mutation
def add_season(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    name: str,
    menu_style: str,
    starts_on: str,
    ends_on: str,
    covers_multiplier_bps: int,
) -> Row:
    """Draft a season. The covers multiplier is explicit and bounded
    (a 10x terrace is a typo, not a plan)."""
    code = v.require_code(code)
    start, end = v.parse_period(starts_on, ends_on)
    if (end - start).days > 366:
        raise ValidationError("a season spans at most a year")
    multiplier = require_bps(covers_multiplier_bps, "covers multiplier basis points", 30000)
    if multiplier == 0:
        raise ValidationError("covers multiplier must be positive; a closed site pauses instead")
    programme = fetch_programme(db, programme_code)
    if programme["status"] == "ended":
        raise StateError(f"programme {programme_code} has ended")
    ensure_new_code(db, "fb_menu_seasons", code, "menu season")
    cursor = db.execute(
        "INSERT INTO fb_menu_seasons (code, programme_id, name, menu_style, starts_on,"
        " ends_on, covers_multiplier_bps, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            programme["id"],
            v.require_text(name, "name"),
            v.require_choice(menu_style, MENU_STYLES, "menu style"),
            start.isoformat(),
            end.isoformat(),
            multiplier,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor, "fb_menu_season.add", "fb_menu_season", int(cursor.lastrowid or 0), {"code": code}
    )
    return get_season(db, code)


def get_season(db: Database, code: str) -> Row:
    return _decorate(db, fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "menu season"))


def list_seasons(
    db: Database, status: str | None = None, programme_code: str | None = None, limit: int = 500
) -> list[Row]:
    rows = list_by_status(db, _SELECT, "s", SEASON_STATUSES, status, limit)
    if programme_code is not None:
        rows = [row for row in rows if row["programme_code"] == programme_code]
    return [_decorate(db, row) for row in rows]


@mutation
def set_season_line(
    db: Database, actor: str, code: str, item_code: str, multiplier_bps: int
) -> Row:
    """Per-item mix multiplier; the item must be on the programme."""
    multiplier = require_bps(multiplier_bps, "item multiplier basis points", 30000)
    row = fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "menu season")
    if row["status"] != "draft":
        raise StateError(f"menu season {code} is {row['status']}; lines change in draft")
    item = active_item(db, item_code)
    on_programme = any(
        int(ln["item_id"]) == int(item["id"])
        for ln in programme_lines(db, int(row["programme_id"]))
    )
    if not on_programme:
        raise ConflictError(
            f"item {item_code} is not on programme {row['programme_code']};"
            " a season cannot multiply a line that does not exist"
        )
    existing = db.query_one(
        "SELECT id FROM fb_menu_season_lines WHERE season_id = ? AND item_id = ?",
        (row["id"], item["id"]),
    )
    if existing:
        db.execute(
            "UPDATE fb_menu_season_lines SET multiplier_bps = ? WHERE id = ?",
            (multiplier, existing["id"]),
        )
    else:
        db.execute(
            "INSERT INTO fb_menu_season_lines (season_id, item_id, multiplier_bps)"
            " VALUES (?, ?, ?)",
            (row["id"], item["id"], multiplier),
        )
    db.audit(
        actor,
        "fb_menu_season.line",
        "fb_menu_season",
        int(row["id"]),
        {"code": code, "item": item_code, "multiplier_bps": multiplier},
    )
    return get_season(db, code)


@mutation
def set_season_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, SEASON_STATUSES, "status")
    row = fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "menu season")
    check_transition(str(row["status"]), status, _TRANSITIONS, "menu season", code)
    if status == "active":
        overlap = db.query_one(
            "SELECT code FROM fb_menu_seasons WHERE programme_id = ? AND status = 'active'"
            " AND id <> ? AND starts_on <= ? AND ends_on >= ?",
            (row["programme_id"], row["id"], row["ends_on"], row["starts_on"]),
        )
        if overlap:
            raise ConflictError(
                f"menu season {overlap['code']} already covers part of"
                f" {row['starts_on']}..{row['ends_on']} for this programme"
            )
    record_status_change(db, actor, "fb_menu_seasons", "fb_menu_season", code, row, status)
    return get_season(db, code)


def _season_on(db: Database, programme_id: int, day: object) -> Row | None:
    return db.query_one(
        "SELECT * FROM fb_menu_seasons WHERE programme_id = ? AND status = 'active'"
        " AND starts_on <= ? AND ends_on >= ?",
        (programme_id, str(day), str(day)),
    )


def forecast(
    db: Database, programme_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Daily adjusted covers and par over a bounded period.

    Days with no active season forecast at base covers -- stated in
    each row, so a gap in season coverage is visible rather than
    smoothed over.
    """
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 92:
        raise ValidationError("forecast spans at most 93 days; split the horizon")
    programme = get_programme(db, programme_code)
    lines = programme["lines"]
    days: list[Row] = []
    day = start
    while day <= end:
        season = _season_on(db, int(programme["id"]), day.isoformat())
        covers_bps = int(season["covers_multiplier_bps"]) if season else 10000
        covers = ceil_div(int(programme["covers_per_day"]) * covers_bps, 10000)
        item_bps: dict[int, int] = {}
        if season:
            for ln in list_child_rows(
                db, "fb_menu_season_lines", "season_id", int(season["id"]), 1000
            ):
                item_bps[int(ln["item_id"])] = int(ln["multiplier_bps"])
        par_total = 0
        cost = 0
        for line in lines:
            base = par_pieces(
                covers,
                int(line["pieces_per_cover_milli"]),
                int(programme["par_days"]),
                int(line["buffer_bps"]),
            )
            adjusted = ceil_div(base * item_bps.get(int(line["item_id"]), 10000), 10000)
            par_total += adjusted
            cost += adjusted * int(line["rental_cents"])
        days.append(
            {
                "date": day.isoformat(),
                "season_code": season["code"] if season else None,
                "covers": covers,
                "par_total_pieces": par_total,
                "daily_cost_cents": cost,
            }
        )
        day += timedelta(days=1)
    return {
        "programme_code": programme_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "days": days,
        "peak_par_pieces": max((int(d["par_total_pieces"]) for d in days), default=0),
        "total_cost_cents": sum(int(d["daily_cost_cents"]) for d in days),
    }
