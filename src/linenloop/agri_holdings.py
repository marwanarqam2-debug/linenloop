"""Farm holdings and their sites: where the work happens.

A holding is the contracting farm business -- a grower, a dairy
group, a food factory -- named by coded customer reference. A site
is one physical place under it: a field packhouse, a milking
parlour, a high-care hall. Sites carry worker capacity because
every later record (a cohort's headcount, a hygiene programme's
wearers, an accommodation block's beds) is bounded by the people
the site can actually hold, and area in centi-hectares so no
float enters. Holdings move ``draft -> active <-> suspended ->
closed``; a site is born active under an active holding and can
be suspended or closed, never quietly deleted.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import (
    customer_code,
    require_count,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

HOLDING_KINDS = ("arable", "dairy", "livestock", "horticulture", "food_factory", "mixed")
SITE_KINDS = (
    "field_packhouse",
    "dairy_unit",
    "livestock_unit",
    "glasshouse",
    "food_factory",
    "depot",
)
HOLDING_STATUSES = ("draft", "active", "suspended", "closed", "cancelled")
_HOLDING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
    "cancelled": (),
}
SITE_STATUSES = ("active", "suspended", "closed")
_SITE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}

_HOLDING_SELECT = "SELECT x.* FROM agri_holdings x"
_SITE_SELECT = (
    "SELECT x.*, h.code AS holding_code, h.name AS holding_name"
    " FROM agri_sites x JOIN agri_holdings h ON h.id = x.holding_id"
)


@mutation
def add_holding(
    db: Database,
    actor: str,
    code: str,
    name: str,
    customer: str,
    region: str,
    holding_kind: str,
) -> Row:
    code = v.require_code(code, "holding code")
    create_coded(
        db,
        actor,
        "agri_holdings",
        "agri_holding",
        "holding",
        {
            "code": code,
            "name": v.require_text(name, "holding name"),
            "customer_code": customer_code(customer),
            "region": v.require_text(region, "region"),
            "holding_kind": v.require_choice(holding_kind, HOLDING_KINDS, "holding kind"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_holding(db, code)


def get_holding(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _HOLDING_SELECT, code, "holding")


def list_holdings(
    db: Database,
    status: str | None = None,
    customer: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, HOLDING_STATUSES)
    return list_select(
        db, _HOLDING_SELECT, "x.code", limit, ("x.status", cleaned), ("x.customer_code", customer)
    )


@mutation
def set_holding_status(db: Database, actor: str, code: str, status: str) -> Row:
    holding = get_holding(db, code)
    if status in ("closed", "suspended"):
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM agri_sites WHERE holding_id = ? AND status = 'active'",
            (holding["id"],),
        )
        if live and int(live["n"]) and status == "closed":
            raise StateError(
                f"holding {code} still has {live['n']} active site(s); close them first"
            )
    move_status(
        db,
        actor,
        "agri_holdings",
        "agri_holding",
        "holding",
        holding,
        status,
        _HOLDING_TRANSITIONS,
    )
    return get_holding(db, code)


@mutation
def add_site(
    db: Database,
    actor: str,
    code: str,
    holding_code: str,
    name: str,
    site_kind: str,
    worker_capacity: int,
    area_centihectares: int = 0,
) -> Row:
    code = v.require_code(code, "site code")
    holding = get_holding(db, holding_code)
    require_active_row(holding, "holding", holding_code)
    create_coded(
        db,
        actor,
        "agri_sites",
        "agri_site",
        "site",
        {
            "code": code,
            "holding_id": int(holding["id"]),
            "name": v.require_text(name, "site name"),
            "site_kind": v.require_choice(site_kind, SITE_KINDS, "site kind"),
            "area_centihectares": require_count(
                area_centihectares, "area centihectares", 0, 100_000_000
            ),
            "worker_capacity": require_count(worker_capacity, "worker capacity", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_site(db, code)


def get_site(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SITE_SELECT, code, "site")


def list_sites(
    db: Database,
    holding_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SITE_STATUSES)
    return list_select(
        db,
        _SITE_SELECT,
        "h.code, x.code",
        limit,
        ("h.code", holding_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_site_status(db: Database, actor: str, code: str, status: str) -> Row:
    site = get_site(db, code)
    if status == "closed":
        open_work = db.query_one(
            "SELECT (SELECT COUNT(*) FROM agri_cohorts WHERE site_id = ?"
            " AND status IN ('planned', 'active'))"
            " + (SELECT COUNT(*) FROM agri_hygiene_programmes WHERE site_id = ?"
            " AND status IN ('draft', 'active', 'suspended'))"
            " + (SELECT COUNT(*) FROM agri_accommodation_blocks WHERE site_id = ?"
            " AND status IN ('draft', 'active')) AS n",
            (site["id"], site["id"], site["id"]),
        )
        if open_work and int(open_work["n"]):
            raise StateError(
                f"site {code} still has {open_work['n']} open cohort/programme/block"
                " record(s); finish them before closing the site"
            )
    move_status(db, actor, "agri_sites", "agri_site", "site", site, status, _SITE_TRANSITIONS)
    return get_site(db, code)


def require_site_capacity(site: Row, people: int, what: str) -> None:
    """Refuse a headcount the site cannot physically hold."""
    if people > int(site["worker_capacity"]):
        raise ValidationError(
            f"{what} {people} exceeds site {site['code']} worker capacity {site['worker_capacity']}"
        )
