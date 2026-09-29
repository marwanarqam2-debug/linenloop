"""Revenue-share settlements: publisher and platform, to the cent.

A settlement covers one listing for one period: gross receipts,
refunds, and the net they leave. The publisher share is basis
points copied from the listing at preparation time, so a later
renegotiation never rewrites a settled period. The split rounds
the publisher share once and gives the platform the remainder,
so publisher plus platform always equals the net exactly --
health checks that identity, and any drift is a broken invariant,
not a rounding shrug.

Settlements move draft, approved, paid. Approval is a
second-person act against the preparer. Payment needs a date at
or after the period end and after approval, because paying out
before the period closes would settle receipts that refunds may
still claw back. A free listing can still settle: usage overage
is revenue, and its split follows the same arithmetic. Periods
for one listing may not overlap, for the same reason metering
periods may not: receipts counted twice are paid twice.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.addons_common import require_cents, require_date_order, split_cents
from linenloop.addons_listings import get_listing
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)

REVENUE_STATUSES = ("draft", "approved", "paid")
_REVENUE_SELECT = (
    "SELECT x.*, l.code AS listing_code, l.publisher, l.title AS listing_title"
    " FROM addons_revenue x JOIN addons_listings l ON l.id = x.listing_id"
)


@mutation
def prepare_settlement(
    db: Database,
    actor: str,
    code: str,
    listing_code: str,
    period_start: str,
    period_end: str,
    gross_cents: int,
    refunds_cents: int = 0,
) -> Row:
    """Prepare a draft settlement, split computed exactly."""
    code = v.require_code(code, "settlement code")
    listing = get_listing(db, listing_code)
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    require_date_order(start, end, "period start", "period end")
    require_cents(gross_cents, "gross cents")
    require_cents(refunds_cents, "refunds cents")
    if refunds_cents > gross_cents:
        raise ValidationError("refunds must not exceed gross receipts")
    overlap = db.query_one(
        "SELECT code FROM addons_revenue WHERE listing_id = ?"
        " AND period_start <= ? AND period_end >= ?",
        (listing["id"], end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(f"settlement period overlaps {overlap['code']} for {listing_code}")
    net = gross_cents - refunds_cents
    share_bps = int(listing["publisher_bps"])
    publisher_cents, platform_cents = split_cents(net, share_bps)
    create_coded(
        db,
        actor,
        "addons_revenue",
        "addons_revenue",
        "settlement",
        {
            "code": code,
            "listing_id": listing["id"],
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "gross_cents": gross_cents,
            "refunds_cents": refunds_cents,
            "net_cents": net,
            "publisher_bps": share_bps,
            "publisher_cents": publisher_cents,
            "platform_cents": platform_cents,
            "prepared_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
        {
            "code": code,
            "listing": listing_code,
            "net_cents": net,
            "publisher_cents": publisher_cents,
        },
    )
    return get_settlement(db, code)


def get_settlement(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _REVENUE_SELECT, code, "settlement")


def list_settlements(
    db: Database,
    listing_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, REVENUE_STATUSES)
    listing = v.require_code(listing_code, "listing code") if listing_code else None
    return list_select(
        db,
        _REVENUE_SELECT,
        "x.period_start, x.code",
        limit,
        ("x.status", cleaned),
        ("l.code", listing),
    )


@mutation
def approve_settlement(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve a draft settlement (second person, split rechecked)."""
    row = get_settlement(db, code)
    if row["status"] != "draft":
        raise StateError(f"settlement {code} is {row['status']}, not draft")
    day = v.parse_date(on, "approval date")
    if day < date.fromisoformat(str(row["period_end"])):
        raise ValidationError("approval date must not be before the period end")
    require_second_person(actor, str(row["prepared_by"]), f"approving settlement {code}")
    publisher_cents, platform_cents = split_cents(int(row["net_cents"]), int(row["publisher_bps"]))
    if (publisher_cents, platform_cents) != (
        int(row["publisher_cents"]),
        int(row["platform_cents"]),
    ):
        raise ConflictError(f"settlement {code} split does not reconcile with its net and share")
    db.execute(
        "UPDATE addons_revenue SET status = 'approved', approved_by = ?,"
        " approved_on = ? WHERE id = ?",
        (actor, day.isoformat(), row["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_revenue.approve",
        "addons_revenue",
        int(row["id"]),
        {"code": code, "on": day.isoformat()},
    )
    return get_settlement(db, code)


@mutation
def pay_settlement(db: Database, actor: str, code: str, on: str) -> Row:
    """Pay an approved settlement on or after its approval date."""
    row = get_settlement(db, code)
    if row["status"] != "approved":
        raise StateError(f"settlement {code} is {row['status']}, not approved")
    day = v.parse_date(on, "payment date")
    if day < date.fromisoformat(str(row["approved_on"])):
        raise ValidationError("payment date must not be before the approval date")
    db.execute(
        "UPDATE addons_revenue SET status = 'paid', paid_on = ? WHERE id = ?",
        (day.isoformat(), row["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_revenue.pay",
        "addons_revenue",
        int(row["id"]),
        {
            "code": code,
            "on": day.isoformat(),
            "publisher_cents": row["publisher_cents"],
        },
    )
    return get_settlement(db, code)


def publisher_totals(db: Database, publisher: str) -> Row:
    """Paid and pending totals for one publisher across listings."""
    code = v.require_code(publisher, "publisher code")
    row = db.query_one(
        "SELECT COUNT(*) AS settlements,"
        " COALESCE(SUM(CASE WHEN r.status = 'paid'"
        "   THEN r.publisher_cents ELSE 0 END), 0) AS paid_cents,"
        " COALESCE(SUM(CASE WHEN r.status = 'approved'"
        "   THEN r.publisher_cents ELSE 0 END), 0) AS approved_cents,"
        " COALESCE(SUM(CASE WHEN r.status = 'draft'"
        "   THEN r.publisher_cents ELSE 0 END), 0) AS draft_cents,"
        " COALESCE(SUM(r.platform_cents), 0) AS platform_cents"
        " FROM addons_revenue r JOIN addons_listings l ON l.id = r.listing_id"
        " WHERE l.publisher = ?",
        (code,),
    )
    result: Row = {"publisher": code}
    if row:
        result.update(row)
    return result
