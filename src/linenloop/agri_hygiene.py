"""Food-factory hygiene garment programmes, by zone.

A programme is one zone's promise: this many wearers, this garment,
changed this many times a day, on these operating days, at this
unit price, audited at this interval against this pass threshold.
Zones carry minimum change frequencies -- high-care and allergen
zones change more often than low-risk ones -- and a programme
below its zone minimum is refused at creation, not discovered at
audit. :func:`demand_check` answers the laundry's question for a
given day: how many pieces, at what cost, and is the programme
actually live and compliant that day.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_cohorts import GARMENT_KINDS
from linenloop.agri_common import (
    require_bps,
    require_cents,
    require_count,
    stamp,
)
from linenloop.agri_holdings import get_site, require_site_capacity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

# Minimum garment changes per wearer per day, by hygiene zone.
ZONE_MINIMUM_CHANGES = {
    "low_risk": 1,
    "raw": 1,
    "cooked": 2,
    "high_care": 2,
    "allergen": 3,
    "sterile": 3,
}
ZONE_KINDS = tuple(ZONE_MINIMUM_CHANGES)
PROGRAMME_STATUSES = ("draft", "active", "suspended", "ended", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("suspended", "ended"),
    "suspended": ("active", "ended"),
    "ended": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, s.code AS site_code, s.name AS site_name"
    " FROM agri_hygiene_programmes x JOIN agri_sites s ON s.id = x.site_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    name: str,
    zone_kind: str,
    garment_kind: str,
    wearers: int,
    changes_per_day: int,
    unit_price_cents: int,
    starts_on: str,
    ends_on: str,
    operating_days_per_week: int = 5,
    pass_threshold_bps: int = 9000,
    audit_interval_days: int = 30,
) -> Row:
    code = v.require_code(code, "hygiene programme code")
    zone = v.require_choice(zone_kind, ZONE_KINDS, "zone kind")
    changes = require_count(changes_per_day, "changes per day", 1, 10)
    minimum = ZONE_MINIMUM_CHANGES[zone]
    if changes < minimum:
        raise ValidationError(
            f"zone {zone} needs at least {minimum} garment change(s) per day;"
            f" {changes} would fail its own hygiene rule"
        )
    start, end = v.parse_period(starts_on, ends_on)
    people = require_count(wearers, "wearers", 1)
    threshold = require_bps(pass_threshold_bps, "pass threshold bps")
    if threshold == 0:
        raise ValidationError("pass threshold bps must be at least 1: a 0% audit passes anything")
    site = get_site(db, site_code)
    require_active_row(site, "site", site_code)
    require_site_capacity(site, people, "programme wearers")
    create_coded(
        db,
        actor,
        "agri_hygiene_programmes",
        "agri_hygiene_programme",
        "hygiene programme",
        {
            "code": code,
            "site_id": int(site["id"]),
            "name": v.require_text(name, "programme name"),
            "zone_kind": zone,
            "garment_kind": v.require_choice(garment_kind, GARMENT_KINDS, "garment kind"),
            "wearers": people,
            "changes_per_day": changes,
            "operating_days_per_week": require_count(
                operating_days_per_week, "operating days per week", 1, 7
            ),
            "unit_price_cents": require_cents(unit_price_cents, "unit price cents", 1),
            "pass_threshold_bps": threshold,
            "audit_interval_days": require_count(
                audit_interval_days, "audit interval days", 1, 365
            ),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "hygiene programme")


def list_programmes(
    db: Database,
    site_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    return list_select(
        db,
        _SELECT,
        "s.code, x.zone_kind, x.code",
        limit,
        ("s.code", site_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_programme(db, code)
    move_status(
        db,
        actor,
        "agri_hygiene_programmes",
        "agri_hygiene_programme",
        "hygiene programme",
        programme,
        status,
        _TRANSITIONS,
    )
    return get_programme(db, code)


def daily_pieces(programme: Row) -> int:
    return int(programme["wearers"]) * int(programme["changes_per_day"])


def demand_check(db: Database, code: str, on: str, days: int = 1) -> Row:
    """Pieces and cost for a span, and whether the programme complies.

    Compliant means active on the day, inside its term, and at or
    above its zone's minimum change frequency -- the last is
    enforced on write, but the check re-derives it so a doctored
    row cannot claim compliance.
    """
    day = v.parse_date(on, "demand date").isoformat()
    span = require_count(days, "days", 1, 366)
    programme = get_programme(db, code)
    per_day = daily_pieces(programme)
    pieces = per_day * span
    compliant = (
        programme["status"] == "active"
        and str(programme["starts_on"]) <= day <= str(programme["ends_on"])
        and int(programme["changes_per_day"]) >= ZONE_MINIMUM_CHANGES[str(programme["zone_kind"])]
    )
    return {
        "programme_code": code,
        "site_code": str(programme["site_code"]),
        "zone_kind": str(programme["zone_kind"]),
        "on": day,
        "days": span,
        "wearers": int(programme["wearers"]),
        "changes_per_day": int(programme["changes_per_day"]),
        "daily_pieces": per_day,
        "weekly_pieces": per_day * int(programme["operating_days_per_week"]),
        "pieces": pieces,
        "cost_cents": pieces * int(programme["unit_price_cents"]),
        "status": str(programme["status"]),
        "compliant": compliant,
    }
