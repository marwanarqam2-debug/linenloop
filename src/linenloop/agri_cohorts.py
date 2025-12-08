"""Seasonal worker cohorts: harvest labour, bounded by the site.

Harvest labour arrives as a cohort: a named group, one site, one
season, a headcount bounded by the site's worker capacity, and a
sets-per-worker garment allowance (enforced in
:mod:`linenloop.agri_issues`). One live cohort per site, season
and span, so two crews cannot quietly double-book the same
packhouse. A cohort completes only when every garment issue
against it is closed.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import require_count, stamp
from linenloop.agri_holdings import get_site, require_site_capacity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

GARMENT_KINDS = (
    "overalls",
    "hi_vis",
    "waterproofs",
    "gloves",
    "boots",
    "aprons",
    "hairnets",
    "thermal_layers",
)
COHORT_STATUSES = ("planned", "active", "completed", "cancelled")
_COHORT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_COHORT_SELECT = (
    "SELECT x.*, s.code AS site_code, s.name AS site_name"
    " FROM agri_cohorts x JOIN agri_sites s ON s.id = x.site_id"
)


@mutation
def add_cohort(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    name: str,
    season: str,
    starts_on: str,
    ends_on: str,
    headcount: int,
    sets_per_worker: int = 1,
) -> Row:
    code = v.require_code(code, "cohort code")
    start, end = v.parse_period(starts_on, ends_on)
    people = require_count(headcount, "headcount", 1)
    cleaned_season = v.require_text(season, "season")
    site = get_site(db, site_code)
    require_active_row(site, "site", site_code)
    require_site_capacity(site, people, "cohort headcount")
    overlap = db.query_one(
        "SELECT code FROM agri_cohorts WHERE site_id = ? AND season = ?"
        " AND status IN ('planned', 'active') AND starts_on <= ? AND ends_on >= ?",
        (site["id"], cleaned_season, end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"site {site_code} already has cohort {overlap['code']} overlapping"
            f" {start}..{end} in that season"
        )
    create_coded(
        db,
        actor,
        "agri_cohorts",
        "agri_cohort",
        "cohort",
        {
            "code": code,
            "site_id": int(site["id"]),
            "name": v.require_text(name, "cohort name"),
            "season": cleaned_season,
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "headcount": people,
            "sets_per_worker": require_count(sets_per_worker, "sets per worker", 1, 20),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_cohort(db, code)


def get_cohort(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _COHORT_SELECT, code, "cohort")


def list_cohorts(
    db: Database,
    site_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, COHORT_STATUSES)
    return list_select(
        db,
        _COHORT_SELECT,
        "x.starts_on, x.code",
        limit,
        ("s.code", site_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_cohort_status(db: Database, actor: str, code: str, status: str) -> Row:
    cohort = get_cohort(db, code)
    if status == "completed":
        open_issues = db.query_one(
            "SELECT COUNT(*) AS n FROM agri_garment_issues"
            " WHERE cohort_id = ? AND status <> 'closed'",
            (cohort["id"],),
        )
        if open_issues and int(open_issues["n"]):
            raise StateError(
                f"cohort {code} has {open_issues['n']} garment issue(s) not closed;"
                " settle returns and losses first"
            )
    move_status(
        db, actor, "agri_cohorts", "agri_cohort", "cohort", cohort, status, _COHORT_TRANSITIONS
    )
    return get_cohort(db, code)
