"""Towel programmes: exchange points, counts and loss.

A programme is one item kind (bath towel, robe, kit towel) at
one owner -- a venue or a gym site, never both and never
neither -- with a par level, an exchange fee, a loss fee and
the loss rate it tolerates. Exchange points apportion the par
without exceeding it. A count reconciles a day exactly: issued
towels came back, were damaged, or are lost, and the charges
follow the programme's fees to the cent. A count whose loss
rate passes the programme limit is flagged, not hidden, and
the loss report ranks programmes so shrinkage has an address.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    insert_child_row,
    ratio_bps,
    require_bps,
    require_cents,
    require_count,
    stamp,
)
from linenloop.leisure_gyms import require_active_site
from linenloop.leisure_venues import require_active_venue
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

ITEM_KINDS = ("bath_towel", "hand_towel", "robe", "kit_towel", "pool_towel", "sheet")
PROGRAMME_STATUSES = ("active", "paused", "ended")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "ended"),
    "paused": ("active", "ended"),
    "ended": (),
}

_SELECT = (
    "SELECT x.*, vn.code AS venue_code, gs.code AS gym_site_code"
    " FROM leisure_towel_programmes x"
    " LEFT JOIN leisure_venues vn ON vn.id = x.venue_id"
    " LEFT JOIN leisure_gym_sites gs ON gs.id = x.gym_site_id"
)
_COUNT_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM leisure_towel_counts x"
    " JOIN leisure_towel_programmes p ON p.id = x.programme_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    par_level: int,
    venue_code: str = "",
    gym_site_code: str = "",
    item_kind: str = "bath_towel",
    exchange_fee_cents: int = 0,
    loss_fee_cents: int = 0,
    max_loss_bps: int = 500,
) -> Row:
    code = v.require_code(code, "towel programme code")
    if bool(venue_code) == bool(gym_site_code):
        raise ValidationError(
            "a towel programme belongs to exactly one owner:"
            " pass --venue or --gym-site, not both and not neither"
        )
    venue_id: int | None = None
    site_id: int | None = None
    if venue_code:
        venue_id = int(require_active_venue(db, venue_code)["id"])
    else:
        site_id = int(require_active_site(db, gym_site_code)["id"])
    create_coded(
        db,
        actor,
        "leisure_towel_programmes",
        "leisure_towel_programme",
        "towel programme",
        {
            "code": code,
            "name": v.require_text(name, "programme name"),
            "venue_id": venue_id,
            "gym_site_id": site_id,
            "item_kind": v.require_choice(item_kind, ITEM_KINDS, "item kind"),
            "par_level": require_count(par_level, "par level", 1),
            "exchange_fee_cents": require_cents(exchange_fee_cents, "exchange fee cents"),
            "loss_fee_cents": require_cents(loss_fee_cents, "loss fee cents"),
            "max_loss_bps": require_bps(max_loss_bps, "max loss bps"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _SELECT, code, "towel programme")
    row["owner_code"] = row["venue_code"] or row["gym_site_code"]
    row["owner_kind"] = "venue" if row["venue_code"] else "gym_site"
    row["exchange_points"] = list_child_rows(
        db, "leisure_exchange_points", "programme_id", int(row["id"]), 10000
    )
    row["point_par"] = sum(int(point["par_level"]) for point in row["exchange_points"])
    return row


def list_programmes(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    rows = list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))
    for row in rows:
        row["owner_code"] = row["venue_code"] or row["gym_site_code"]
        row["owner_kind"] = "venue" if row["venue_code"] else "gym_site"
    return rows


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_programme(db, code)
    move_status(
        db,
        actor,
        "leisure_towel_programmes",
        "leisure_towel_programme",
        "towel programme",
        programme,
        status,
        _TRANSITIONS,
    )
    return get_programme(db, code)


@mutation
def add_exchange_point(
    db: Database, actor: str, programme_code: str, name: str, par_level: int
) -> Row:
    programme = get_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"programme {programme_code} is {programme['status']}; it opens no points")
    point_name = v.require_text(name, "exchange point name")
    par = require_count(par_level, "point par level", 1)
    if int(programme["point_par"]) + par > int(programme["par_level"]):
        raise ConflictError(
            f"exchange points would hold {int(programme['point_par']) + par} towels,"
            f" past programme {programme_code} par {programme['par_level']}"
        )
    if any(
        str(point["name"]).lower() == point_name.lower() for point in programme["exchange_points"]
    ):
        raise ConflictError(f"programme {programme_code} already has a point {point_name}")
    insert_child_row(
        db,
        "leisure_exchange_points",
        {"programme_id": int(programme["id"]), "name": point_name, "par_level": par},
    )
    audit_row(
        db,
        actor,
        "leisure_towel_programme.point_add",
        "leisure_towel_programme",
        int(programme["id"]),
        {"code": programme_code, "point": point_name, "par_level": par},
    )
    return get_programme(db, programme_code)


@mutation
def add_count(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    counted_on: str,
    issued_count: int,
    returned_count: int,
    damaged_count: int = 0,
) -> Row:
    """Reconcile one day: issued = returned + lost, damaged subset."""
    code = v.require_code(code, "towel count code")
    day = v.parse_date(counted_on, "count date")
    issued = require_count(issued_count, "issued count")
    returned = require_count(returned_count, "returned count")
    damaged = require_count(damaged_count, "damaged count")
    if returned > issued:
        raise ValidationError(f"returned {returned} exceeds issued {issued}")
    if damaged > returned:
        raise ValidationError(f"damaged {damaged} exceeds returned {returned}")
    programme = get_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"programme {programme_code} is {programme['status']}; it takes no counts")
    if issued > int(programme["par_level"]):
        raise ValidationError(
            f"issued {issued} exceeds programme {programme_code} par level {programme['par_level']}"
        )
    lost = issued - returned
    loss_bps = ratio_bps(lost, issued)
    exchange_charge = issued * int(programme["exchange_fee_cents"])
    loss_charge = lost * int(programme["loss_fee_cents"])
    create_coded(
        db,
        actor,
        "leisure_towel_counts",
        "leisure_towel_count",
        "towel count",
        {
            "code": code,
            "programme_id": int(programme["id"]),
            "counted_on": day.isoformat(),
            "issued_count": issued,
            "returned_count": returned,
            "damaged_count": damaged,
            "lost_count": lost,
            "loss_bps": loss_bps,
            "exchange_charge_cents": exchange_charge,
            "loss_charge_cents": loss_charge,
            "total_charge_cents": exchange_charge + loss_charge,
            "exceeds_limit": 1 if loss_bps > int(programme["max_loss_bps"]) else 0,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_count(db, code)


def get_count(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _COUNT_SELECT, code, "towel count")


def list_counts(db: Database, programme_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_select(
        db, _COUNT_SELECT, "x.counted_on, x.code", limit, ("p.code", programme_code or None)
    )


def loss_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Programmes ranked by loss rate over a period, worst first."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT p.code AS programme_code,"
        " COALESCE(vn.code, gs.code) AS owner_code, p.max_loss_bps,"
        " COUNT(*) AS counts, COALESCE(SUM(x.issued_count), 0) AS issued,"
        " COALESCE(SUM(x.returned_count), 0) AS returned,"
        " COALESCE(SUM(x.damaged_count), 0) AS damaged,"
        " COALESCE(SUM(x.lost_count), 0) AS lost,"
        " COALESCE(SUM(x.total_charge_cents), 0) AS total_charge_cents,"
        " COALESCE(SUM(x.exceeds_limit), 0) AS breaches"
        " FROM leisure_towel_counts x"
        " JOIN leisure_towel_programmes p ON p.id = x.programme_id"
        " LEFT JOIN leisure_venues vn ON vn.id = p.venue_id"
        " LEFT JOIN leisure_gym_sites gs ON gs.id = p.gym_site_id"
        " WHERE x.status = 'recorded' AND x.counted_on BETWEEN ? AND ?"
        " GROUP BY p.code, owner_code, p.max_loss_bps",
        (start.isoformat(), end.isoformat()),
    )
    for row in rows:
        row["loss_bps"] = ratio_bps(int(row["lost"]), int(row["issued"]))
        row["over_limit"] = int(row["loss_bps"]) > int(row["max_loss_bps"])
    rows.sort(key=lambda row: (-int(row["loss_bps"]), str(row["programme_code"])))
    return rows
