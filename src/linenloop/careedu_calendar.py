"""Term/holiday calendar, par levels and demand profiles.

Term, holiday, exam and sports-season periods scale demand and par
by stated basis points. Periods may not overlap -- a date answers to
exactly one profile -- and a date with no period is a typed
not-found, never an assumed term-time default.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.careedu_common import (
    bps_amount,
    ceil_div,
    date_range,
    fetch_coded,
    fetch_institution,
    insert_coded,
    insert_row,
    ratio_bps,
    require_active,
    require_strict_int,
    row_by_id,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.items import get_item
from linenloop.records import list_select

TERM_KINDS = ("term", "holiday", "exam", "sports_season", "intake")
TERM_STATUSES = ("planned", "active", "closed")
PROFILE_KINDS = ("boarding", "day", "sports", "resident")
_SELECT = (
    "SELECT t.*, i.code AS institution_code FROM careedu_terms t"
    " JOIN careedu_institutions i ON i.id = t.institution_id"
)
_PROFILE_SELECT = (
    "SELECT d.*, i.code AS institution_code FROM careedu_demand_profiles d"
    " JOIN careedu_institutions i ON i.id = d.institution_id"
)


@mutation
def add_term(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    kind: str,
    name: str,
    starts_on: str,
    ends_on: str,
    demand_bps: int,
    par_bps: int,
) -> Row:
    """Add a calendar period; overlaps at the institution conflict."""
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    starts, ends = date_range(starts_on, ends_on, "term")
    overlap = db.query_one(
        "SELECT code FROM careedu_terms WHERE institution_id = ?"
        " AND starts_on <= ? AND ends_on >= ?",
        (institution["id"], ends.isoformat(), starts.isoformat()),
    )
    if overlap:
        raise ConflictError(f"term overlaps {overlap['code']} at institution {institution_code}")
    insert_coded(
        db,
        actor,
        "careedu_terms",
        "careedu_term",
        code,
        {
            "institution_id": int(institution["id"]),
            "kind": v.require_choice(kind, TERM_KINDS, "term kind"),
            "name": v.require_text(name, "name"),
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
            "demand_bps": require_strict_int(demand_bps, "demand bps", 0, 100000),
            "par_bps": require_strict_int(par_bps, "par bps", 0, 100000),
        },
    )
    return fetch_coded(db, "careedu_terms", code, "term", _SELECT + " WHERE t.code = ?")


def list_terms(db: Database, institution_code: str, limit: int = 500) -> list[Row]:
    institution = fetch_institution(db, institution_code)
    return list_select(
        db, _SELECT, "t.starts_on, t.code", limit, ("t.institution_id", int(institution["id"]))
    )


def term_on(db: Database, institution_id: int, on: date) -> Row:
    """The one period covering a date, or a typed not-found."""
    row = db.query_one(
        "SELECT * FROM careedu_terms WHERE institution_id = ? AND starts_on <= ? AND ends_on >= ?",
        (institution_id, on.isoformat(), on.isoformat()),
    )
    if row is None:
        raise NotFoundError(f"no calendar period covers {on.isoformat()} at this institution")
    return row


@mutation
def set_par_level(
    db: Database,
    actor: str,
    institution_code: str,
    item_code: str,
    base_par: int,
    min_par: int,
) -> Row:
    """State base and minimum par for one item; restating updates in place."""
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    item = get_item(db, item_code)
    base = require_strict_int(base_par, "base par", 0, 1000000)
    minimum = require_strict_int(min_par, "minimum par", 0, 1000000)
    if minimum > base:
        raise ConflictError("minimum par must not exceed base par")
    existing = db.query_one(
        "SELECT id FROM careedu_par_levels WHERE institution_id = ? AND item_id = ?",
        (institution["id"], item["id"]),
    )
    if existing:
        db.execute(
            "UPDATE careedu_par_levels SET base_par = ?, min_par = ?, actor = ?,"
            " created_at = ? WHERE id = ?",
            (base, minimum, actor, utc_now(), existing["id"]),
        )
        db.audit(
            actor,
            "careedu_par.set",
            "careedu_par",
            int(existing["id"]),
            {"institution": institution_code, "item": item_code, "base_par": base},
        )
        row_id = int(existing["id"])
    else:
        row_id = insert_row(
            db,
            actor,
            "careedu_par_levels",
            "careedu_par",
            "careedu_par.set",
            {
                "institution_id": int(institution["id"]),
                "item_id": int(item["id"]),
                "base_par": base,
                "min_par": minimum,
                "actor": actor,
                "created_at": utc_now(),
            },
            {"institution": institution_code, "item": item_code, "base_par": base},
        )
    row = row_by_id(db, "careedu_par_levels", row_id)
    row["institution_code"] = institution_code
    row["item_code"] = item_code
    return row


def effective_par(base_par: int, par_bps: int, min_par: int) -> int:
    """Scaled par, rounded up, never below the stated minimum.

    The minimum is a floor the operator stated, not a silent clamp:
    holiday scaling may reduce par, but not under the level the
    institution said it must always hold.
    """
    return max(min_par, ceil_div(base_par * par_bps, 10000))


def par_report(
    db: Database, institution_code: str, on: str, on_hand: dict[str, int]
) -> dict[str, object]:
    """Effective par per item on a date against stated on-hand counts.

    Every par item must be counted: an uncounted item is refused
    rather than read as zero, and counts for unknown items refuse too.
    """
    institution = fetch_institution(db, institution_code)
    day = v.parse_date(on, "par date")
    term = term_on(db, int(institution["id"]), day)
    rows = db.query(
        "SELECT p.*, it.code AS item_code FROM careedu_par_levels p"
        " JOIN items it ON it.id = p.item_id WHERE p.institution_id = ? ORDER BY it.code",
        (institution["id"],),
    )
    known = {str(r["item_code"]) for r in rows}
    unknown = sorted(set(on_hand) - known)
    if unknown:
        raise ConflictError(f"on-hand counts name items with no par level: {', '.join(unknown)}")
    lines: list[dict[str, object]] = []
    shortages = 0
    for row in rows:
        item_code = str(row["item_code"])
        if item_code not in on_hand:
            raise ConflictError(f"on-hand count missing for item {item_code}")
        held = require_strict_int(on_hand[item_code], f"on hand {item_code}", 0, 1000000)
        par = effective_par(int(row["base_par"]), int(term["par_bps"]), int(row["min_par"]))
        short = max(0, par - held)
        shortages += 1 if short else 0
        lines.append(
            {
                "item_code": item_code,
                "base_par": int(row["base_par"]),
                "effective_par": par,
                "on_hand": held,
                "shortage": short,
                "cover_bps": ratio_bps(held, par) if par else 10000,
            }
        )
    return {
        "institution_code": institution_code,
        "on": day.isoformat(),
        "term_code": str(term["code"]),
        "term_kind": str(term["kind"]),
        "par_bps": int(term["par_bps"]),
        "lines": lines,
        "shortage_items": shortages,
    }


@mutation
def add_demand_profile(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    kind: str,
    pieces_per_person_week: int,
    sports_kits_per_week: int,
) -> Row:
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    insert_coded(
        db,
        actor,
        "careedu_demand_profiles",
        "careedu_demand_profile",
        code,
        {
            "institution_id": int(institution["id"]),
            "kind": v.require_choice(kind, PROFILE_KINDS, "profile kind"),
            "pieces_per_person_week": require_strict_int(
                pieces_per_person_week, "pieces per person week", 0, 10000
            ),
            "sports_kits_per_week": require_strict_int(
                sports_kits_per_week, "sports kits per week", 0, 100000
            ),
        },
    )
    return fetch_coded(
        db, "careedu_demand_profiles", code, "demand profile", _PROFILE_SELECT + " WHERE d.code = ?"
    )


def demand_forecast(
    db: Database, institution_code: str, profile_code: str, on: str, days: int
) -> dict[str, object]:
    """Expected pieces over a stated horizon from active headcount.

    Exact integer arithmetic: weekly pieces scale by the covering
    period's demand bps (half away from zero, once), then pro-rate by
    days/7 rounding up -- a part-week still needs its laundry done.
    Sports kits are a stated weekly count, scaled the same way.
    """
    institution = fetch_institution(db, institution_code)
    profile = fetch_coded(db, "careedu_demand_profiles", profile_code, "demand profile")
    if int(profile["institution_id"]) != int(institution["id"]):
        raise ConflictError(f"profile {profile_code} is not at institution {institution_code}")
    horizon = require_strict_int(days, "days", 1, 366)
    day = v.parse_date(on, "forecast date")
    term = term_on(db, int(institution["id"]), day)
    headcount_row = db.query_one(
        "SELECT COUNT(*) AS n FROM careedu_people WHERE institution_id = ? AND status = 'active'",
        (institution["id"],),
    )
    headcount = int(headcount_row["n"]) if headcount_row else 0
    weekly = bps_amount(headcount * int(profile["pieces_per_person_week"]), int(term["demand_bps"]))
    kits_weekly = bps_amount(int(profile["sports_kits_per_week"]), int(term["demand_bps"]))
    return {
        "institution_code": institution_code,
        "profile_code": profile_code,
        "on": day.isoformat(),
        "days": horizon,
        "term_code": str(term["code"]),
        "term_kind": str(term["kind"]),
        "demand_bps": int(term["demand_bps"]),
        "active_people": headcount,
        "weekly_pieces": weekly,
        "expected_pieces": ceil_div(weekly * horizon, 7),
        "weekly_sports_kits": kits_weekly,
        "expected_sports_kits": ceil_div(kits_weekly * horizon, 7),
    }
