"""Peak seasons and the hire quote.

Prom week, wedding season and Halloween are when the rail earns.
A season names a category (or ``all``), an inclusive window and an
uplift in basis points, guarded at half again the daily rate: past
that the counter is gouging, and the guardrail makes the policy a
refusal rather than a memo. Seasons for one category may not
overlap while active, so a quote never has to choose between two
uplifts -- the applicable season is unique or absent, and a
category season beats an ``all`` season covering the same day
because the specific price is the honest one. The quote prices a
garment or ensemble for a range, with member terms when a member
is named, and persists nothing: it is the number the counter says
out loud before the booking writes it down.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_common import (
    MAX_UPLIFT_BPS,
    bps_amount,
    category,
    hire_days,
    price_hire,
    require_bps,
    require_cents,
    require_date_order,
)
from linenloop.attire_ensembles import ensemble_replacement_cents, get_ensemble
from linenloop.attire_garments import get_garment, require_hireable
from linenloop.attire_members import get_member, require_bookable_member
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp

SEASON_STATUSES = ("active", "cancelled")
_SEASON_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("cancelled",),
    "cancelled": ("active",),
}
_SELECT = "SELECT x.* FROM attire_seasons x"


@mutation
def add_season(
    db: Database,
    actor: str,
    code: str,
    name: str,
    starts_on: str,
    ends_on: str,
    uplift_bps: int,
    *,
    category_name: str = "all",
) -> Row:
    """Declare a peak window; overlaps in one category refuse."""
    code = v.require_code(code, "season code")
    starts = v.parse_date(starts_on, "starts on")
    ends = v.parse_date(ends_on, "ends on")
    require_date_order(starts, ends, "starts on", "ends on")
    checked_category = category(category_name, allow_all=True)
    uplift = require_bps(uplift_bps, "peak uplift basis points", MAX_UPLIFT_BPS)
    if uplift == 0:
        raise ValidationError("peak uplift basis points must be at least 1")
    _require_no_overlap(db, checked_category, starts, ends, exclude_id=None)
    create_coded(
        db,
        actor,
        "attire_seasons",
        "attire_season",
        "season",
        {
            "code": code,
            "name": v.require_text(name, "season name"),
            "category": checked_category,
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "uplift_bps": uplift,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_season(db, code)


def _require_no_overlap(
    db: Database, category_name: str, starts: date, ends: date, exclude_id: int | None
) -> None:
    clash = db.query_one(
        "SELECT code FROM attire_seasons WHERE status = 'active' AND category = ?"
        " AND starts_on <= ? AND ends_on >= ? AND (? IS NULL OR id <> ?)",
        (category_name, ends.isoformat(), starts.isoformat(), exclude_id, exclude_id),
    )
    if clash:
        raise ConflictError(f"season {clash['code']} already covers {category_name} in that window")


def get_season(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "season")


def list_seasons(
    db: Database,
    status: str | None = None,
    category_name: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SEASON_STATUSES)
    cat = category(category_name, allow_all=True) if category_name else None
    return list_select(
        db, _SELECT, "x.starts_on, x.code", limit, ("x.status", cleaned), ("x.category", cat)
    )


@mutation
def set_season_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Cancel a season, or reactivate one if its window is still free."""
    season = get_season(db, code)
    target = v.require_choice(status, SEASON_STATUSES, "status")
    if target == "active":
        _require_no_overlap(
            db,
            str(season["category"]),
            date.fromisoformat(str(season["starts_on"])),
            date.fromisoformat(str(season["ends_on"])),
            exclude_id=int(season["id"]),
        )
    move_status(
        db,
        actor,
        "attire_seasons",
        "attire_season",
        "season",
        season,
        target,
        _SEASON_TRANSITIONS,
    )
    return get_season(db, code)


def applicable_season(db: Database, category_name: str, on: date) -> Row | None:
    """The season pricing a hire that starts on ``on``, if any.

    The start date decides the whole hire: a booking straddling the
    season boundary is priced once, at the rate the customer saw
    when they reserved, not split across two prices mid-wear.
    """
    rows = db.query(
        "SELECT * FROM attire_seasons WHERE status = 'active'"
        " AND category IN (?, 'all') AND starts_on <= ? AND ends_on >= ?"
        " ORDER BY CASE WHEN category = ? THEN 0 ELSE 1 END",
        (category_name, on.isoformat(), on.isoformat(), category_name),
    )
    return rows[0] if rows else None


def quote_hire(
    db: Database,
    starts_on: str,
    ends_on: str,
    *,
    garment_code: str = "",
    ensemble_code: str = "",
    member_code: str = "",
    credits_requested_cents: int = 0,
) -> Row:
    """Price a hire exactly as booking it would, writing nothing."""
    if bool(garment_code) == bool(ensemble_code):
        raise ValidationError("quote exactly one of garment or ensemble")
    starts = v.parse_date(starts_on, "starts on")
    ends = v.parse_date(ends_on, "ends on")
    days = hire_days(starts, ends)
    if garment_code:
        garment = get_garment(db, garment_code)
        require_hireable(garment)
        daily = int(garment["daily_rate_cents"])
        replacement = int(garment["replacement_cents"])
        deposit_bps = int(garment["deposit_bps"])
        cat = str(garment["category"])
        target = garment_code
    else:
        ensemble = get_ensemble(db, ensemble_code)
        if ensemble["status"] != "active":
            raise StateError(f"ensemble {ensemble_code} is {ensemble['status']}, not active")
        daily = int(ensemble["daily_rate_cents"])
        replacement = ensemble_replacement_cents(db, int(ensemble["id"]))
        deposit_bps = int(ensemble["deposit_bps"])
        cat = str(ensemble["category"])
        target = ensemble_code
    season = applicable_season(db, cat, starts)
    uplift_bps = int(season["uplift_bps"]) if season else 0
    discount_bps = 0
    balance = 0
    if member_code:
        member = get_member(db, member_code)
        require_bookable_member(member, starts)
        discount_bps = int(member["discount_bps"])
        balance = int(member["credits_balance_cents"])
    elif credits_requested_cents:
        raise ValidationError("credits requested need a member to spend them")
    require_cents(credits_requested_cents, "credits requested")
    priced = price_hire(daily, days, uplift_bps, discount_bps, credits_requested_cents, balance)
    return {
        "target": target,
        "category": cat,
        "starts_on": starts.isoformat(),
        "ends_on": ends.isoformat(),
        "daily_rate_cents": daily,
        "season_code": str(season["code"]) if season else "",
        "uplift_bps": uplift_bps,
        "discount_bps": discount_bps,
        "deposit_cents": bps_amount(replacement, deposit_bps),
        "replacement_cents": replacement,
        **priced,
    }
