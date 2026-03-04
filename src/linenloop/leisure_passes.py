"""Season passes: prepaid admissions redeemed against fixtures.

A pass belongs to one venue and one holder reference for a
season window, includes a fixed number of fixtures, and is
redeemed one fixture at a time. Redemption checks the whole
chain: the pass is active, the fixture is at the pass's venue,
is not cancelled, falls inside the season window, has not
already admitted this pass, and the included fixtures are not
exhausted. The used count is the admissions beneath it, kept
in step on every redemption.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    insert_child_row,
    ratio_bps,
    reference_code,
    require_cents,
    require_count,
    round_div,
    stamp,
)
from linenloop.leisure_fixtures import get_fixture
from linenloop.leisure_venues import require_active_venue
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

PASS_STATUSES = ("active", "suspended", "expired", "refunded")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "expired", "refunded"),
    "suspended": ("active", "expired", "refunded"),
    "expired": (),
    "refunded": (),
}

_SELECT = (
    "SELECT x.*, vn.code AS venue_code FROM leisure_season_passes x"
    " JOIN leisure_venues vn ON vn.id = x.venue_id"
)


def _with_value(row: Row) -> Row:
    included = int(row["included_fixtures"])
    used = int(row["used_count"])
    row["remaining_fixtures"] = included - used
    row["used_bps"] = ratio_bps(used, included)
    row["price_per_fixture_cents"] = round_div(int(row["price_cents"]), included)
    return row


@mutation
def add_pass(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    holder_ref: str,
    season_label: str,
    starts_on: str,
    ends_on: str,
    included_fixtures: int,
    price_cents: int = 0,
) -> Row:
    code = v.require_code(code, "season pass code")
    holder = reference_code(holder_ref, "holder reference")
    start, end = v.parse_period(starts_on, ends_on)
    venue = require_active_venue(db, venue_code)
    clash = db.query_one(
        "SELECT code FROM leisure_season_passes"
        " WHERE venue_id = ? AND holder_ref = ? AND season_label = ?"
        " AND status IN ('active', 'suspended')",
        (venue["id"], holder, v.require_text(season_label, "season label")),
    )
    if clash:
        raise ConflictError(
            f"holder {holder} already holds pass {clash['code']} for {season_label} at {venue_code}"
        )
    create_coded(
        db,
        actor,
        "leisure_season_passes",
        "leisure_season_pass",
        "season pass",
        {
            "code": code,
            "venue_id": int(venue["id"]),
            "holder_ref": holder,
            "season_label": v.require_text(season_label, "season label"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "price_cents": require_cents(price_cents, "pass price cents"),
            "included_fixtures": require_count(included_fixtures, "included fixtures", 1, 1000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_pass(db, code)


def get_pass(db: Database, code: str) -> Row:
    row = _with_value(fetch_coded_row(db, _SELECT, code, "season pass"))
    admissions = db.query(
        "SELECT a.*, fx.code AS fixture_code FROM leisure_pass_admissions a"
        " JOIN leisure_fixtures fx ON fx.id = a.fixture_id"
        " WHERE a.pass_id = ? ORDER BY a.admitted_on, fx.code",
        (row["id"],),
    )
    row["admissions"] = admissions
    return row


def list_passes(
    db: Database,
    venue_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PASS_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "x.ends_on, x.code",
        limit,
        ("vn.code", venue_code or None),
        ("x.status", cleaned),
    )
    return [_with_value(row) for row in rows]


@mutation
def set_pass_status(db: Database, actor: str, code: str, status: str) -> Row:
    season_pass = get_pass(db, code)
    move_status(
        db,
        actor,
        "leisure_season_passes",
        "leisure_season_pass",
        "season pass",
        season_pass,
        status,
        _TRANSITIONS,
    )
    return get_pass(db, code)


@mutation
def redeem_pass(db: Database, actor: str, code: str, fixture_code: str, admitted_on: str) -> Row:
    """Admit the holder to one fixture, checking the whole chain."""
    day = v.parse_date(admitted_on, "admission date")
    season_pass = get_pass(db, code)
    if season_pass["status"] != "active":
        raise StateError(f"season pass {code} is {season_pass['status']}; it admits nobody")
    fixture = get_fixture(db, fixture_code)
    if int(fixture["venue_id"]) != int(season_pass["venue_id"]):
        raise ValidationError(
            f"fixture {fixture_code} is at venue {fixture['venue_code']},"
            f" not pass {code}'s venue {season_pass['venue_code']}"
        )
    if fixture["status"] == "cancelled":
        raise StateError(f"fixture {fixture_code} is cancelled; it admits nobody")
    fixture_day = str(fixture["starts_at"])[:10]
    if not str(season_pass["starts_on"]) <= fixture_day <= str(season_pass["ends_on"]):
        raise ValidationError(
            f"fixture {fixture_code} on {fixture_day} sits outside pass {code}"
            f" season {season_pass['starts_on']}..{season_pass['ends_on']}"
        )
    if int(season_pass["used_count"]) >= int(season_pass["included_fixtures"]):
        raise ConflictError(
            f"pass {code} has used all {season_pass['included_fixtures']} included fixtures"
        )
    if any(str(row["fixture_code"]) == fixture_code for row in season_pass["admissions"]):
        raise ConflictError(f"pass {code} already admitted its holder to {fixture_code}")
    insert_child_row(
        db,
        "leisure_pass_admissions",
        {
            "pass_id": int(season_pass["id"]),
            "fixture_id": int(fixture["id"]),
            "admitted_on": day.isoformat(),
        },
    )
    db.execute(
        "UPDATE leisure_season_passes SET used_count = used_count + 1 WHERE id = ?",
        (season_pass["id"],),
    )
    audit_row(
        db,
        actor,
        "leisure_season_pass.redeem",
        "leisure_season_pass",
        int(season_pass["id"]),
        {"code": code, "fixture": fixture_code, "admitted_on": day.isoformat()},
    )
    return get_pass(db, code)


def pass_admissions(db: Database, pass_id: int) -> list[Row]:
    return list_child_rows(db, "leisure_pass_admissions", "pass_id", pass_id, 10000)
