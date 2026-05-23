"""Seasons: when a property is open, and what peak costs.

A holiday park is not open all year, and the weeks it is full
are not priced like the weeks it is quiet. A season bounds an
opening window for one property and carries the peak uplift, in
basis points over the pack price, that changeovers inside the
window are quoted at. Seasons for one property never overlap --
two windows claiming the same night at different uplifts would
make every quote ambiguous -- and only an open season admits
park bookings or prices a changeover. Serviced apartments and
halls may declare seasons too (a summer let, a conference
window); the booking rule that demands one applies to parks.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp
from linenloop.stay_common import require_bps, require_date_range, require_no_overlap
from linenloop.stay_properties import get_property

SEASON_STATUSES = ("draft", "open", "closed", "cancelled")
_SEASON_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("closed",),
    "closed": (),
    "cancelled": (),
}
_SEASON_SELECT = (
    "SELECT x.*, p.code AS property_code, p.kind AS property_kind"
    " FROM stay_seasons x JOIN stay_properties p ON p.id = x.property_id"
)


@mutation
def add_season(
    db: Database,
    actor: str,
    code: str,
    property_code: str,
    name: str,
    opens_on: str,
    closes_on: str,
    peak_bps: int = 0,
) -> Row:
    """Declare a season window that overlaps no live sibling."""
    prop = get_property(db, property_code)
    if prop["status"] == "retired":
        raise StateError(f"stay property {property_code} is retired; it takes no seasons")
    opens, closes = require_date_range(opens_on, closes_on, "opens on", "closes on")
    if (closes - opens).days > 366:
        raise StateError("a season spans at most 367 days; declare the next one separately")
    require_no_overlap(
        db,
        "SELECT code FROM stay_seasons WHERE property_id = ?"
        " AND status IN ('draft', 'open') AND opens_on <= ? AND ? <= closes_on"
        " ORDER BY code LIMIT 1",
        (prop["id"], closes.isoformat(), opens.isoformat()),
        f"season overlaps a live season of property {property_code}",
    )
    code = v.require_code(code, "season code")
    create_coded(
        db,
        actor,
        "stay_seasons",
        "stay_season",
        "stay season",
        {
            "code": code,
            "property_id": int(prop["id"]),
            "name": v.require_text(name, "season name"),
            "opens_on": opens.isoformat(),
            "closes_on": closes.isoformat(),
            "peak_bps": require_bps(peak_bps, "peak basis points"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_season(db, code)


def get_season(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SEASON_SELECT, code, "stay season")


def list_seasons(
    db: Database,
    property_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SEASON_STATUSES)
    return list_select(
        db,
        _SEASON_SELECT,
        "x.opens_on, x.code",
        limit,
        ("p.code", property_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_season_status(db: Database, actor: str, code: str, status: str) -> Row:
    season = get_season(db, code)
    if status.strip().lower() == "open":
        # Re-check at opening: a sibling may have opened over this
        # window while both were drafts is impossible (drafts also
        # block), but a closed sibling reopening is refused by the
        # transition table, so this guards the invariant directly.
        require_no_overlap(
            db,
            "SELECT code FROM stay_seasons WHERE property_id = ? AND id <> ?"
            " AND status = 'open' AND opens_on <= ? AND ? <= closes_on"
            " ORDER BY code LIMIT 1",
            (
                season["property_id"],
                season["id"],
                season["closes_on"],
                season["opens_on"],
            ),
            f"season {code} overlaps an open season",
        )
    move_status(
        db,
        actor,
        "stay_seasons",
        "stay_season",
        "stay season",
        season,
        status,
        _SEASON_TRANSITIONS,
    )
    return get_season(db, code)


def covering_season(db: Database, property_id: int, day: date) -> Row | None:
    """The open season covering ``day`` for a property, if any."""
    return db.query_one(
        "SELECT * FROM stay_seasons WHERE property_id = ? AND status = 'open'"
        " AND opens_on <= ? AND ? <= closes_on ORDER BY opens_on LIMIT 1",
        (property_id, day.isoformat(), day.isoformat()),
    )


def require_park_season(
    db: Database, property_id: int, property_code: str, first_night: date, last_night: date
) -> Row:
    """The open season covering a whole park stay, or a refusal."""
    season = covering_season(db, property_id, first_night)
    if season is None or str(season["closes_on"]) < last_night.isoformat():
        raise StateError(
            f"holiday park {property_code} has no open season covering"
            f" {first_night.isoformat()} to {last_night.isoformat()};"
            " the park is shut for part of that stay"
        )
    return season


def peak_bps_on(db: Database, property_id: int, day: date) -> int:
    """The peak uplift in force on ``day``; zero outside a season."""
    season = covering_season(db, property_id, day)
    return int(season["peak_bps"]) if season else 0
