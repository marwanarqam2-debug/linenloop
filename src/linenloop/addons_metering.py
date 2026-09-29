"""Usage metering: exact call counts and overage pricing.

Each installation meters by period: how many calls it made, how
many were included, and the exact cent price of each call beyond
the allowance. Overage is counted, never estimated -- calls minus
included, floored at zero by arithmetic rather than by clamping
an input -- and priced by exact integer multiplication, so a
tenant can recompute the bill from the row alone.

A period is recorded open, may be corrected while open by
recording more calls against it, and is closed on an explicit
date at or after the period end. Closed periods are immutable:
the bill was issued from them. Periods for one installation may
not overlap, because a call counted in two periods is charged
twice. Metering a disabled installation is allowed for the
period it ran; metering an uninstalled one is refused, since
uninstall already demanded closed metering.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.addons_common import require_cents, require_count, require_date_order
from linenloop.addons_installs import get_installation
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

USAGE_STATUSES = ("open", "closed")
_USAGE_SELECT = (
    "SELECT x.*, i.code AS installation_code, i.tenant, i.site,"
    " l.code AS listing_code"
    " FROM addons_usage x"
    " JOIN addons_installations i ON i.id = x.installation_id"
    " JOIN addons_listings l ON l.id = i.listing_id"
)


def overage(calls: int, included_calls: int, unit_price_cents: int) -> tuple[int, int]:
    """(overage calls, overage cents), exact integer arithmetic."""
    excess = calls - included_calls
    if excess < 0:
        excess = 0
    return excess, excess * unit_price_cents


@mutation
def record_usage(
    db: Database,
    actor: str,
    code: str,
    installation_code: str,
    period_start: str,
    period_end: str,
    calls: int,
    included_calls: int,
    unit_price_cents: int,
) -> Row:
    """Open a metering period for an installation, priced exactly."""
    code = v.require_code(code, "usage code")
    install = get_installation(db, installation_code)
    if install["status"] == "uninstalled":
        raise StateError(f"installation {installation_code} is uninstalled; metering is closed")
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    require_date_order(start, end, "period start", "period end")
    if start < date.fromisoformat(str(install["installed_on"])):
        raise ValidationError("period start must not be before the install date")
    require_count(calls, "calls", 0, 10**12)
    require_count(included_calls, "included calls", 0, 10**12)
    require_cents(unit_price_cents, "unit price cents")
    overlap = db.query_one(
        "SELECT code FROM addons_usage WHERE installation_id = ?"
        " AND period_start <= ? AND period_end >= ?",
        (install["id"], end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"usage period overlaps {overlap['code']} for installation {installation_code}"
        )
    excess, cents = overage(calls, included_calls, unit_price_cents)
    create_coded(
        db,
        actor,
        "addons_usage",
        "addons_usage",
        "usage period",
        {
            "code": code,
            "installation_id": install["id"],
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "calls": calls,
            "included_calls": included_calls,
            "unit_price_cents": unit_price_cents,
            "overage_calls": excess,
            "overage_cents": cents,
            "created_by": actor,
            "created_at": stamp(),
        },
        {
            "code": code,
            "installation": installation_code,
            "calls": calls,
            "overage_cents": cents,
        },
    )
    return get_usage(db, code)


def get_usage(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _USAGE_SELECT, code, "usage period")


def list_usage(
    db: Database,
    installation_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, USAGE_STATUSES)
    install = v.require_code(installation_code, "installation code") if installation_code else None
    return list_select(
        db,
        _USAGE_SELECT,
        "x.period_start, x.code",
        limit,
        ("x.status", cleaned),
        ("i.code", install),
    )


@mutation
def add_calls(db: Database, actor: str, code: str, extra_calls: int) -> Row:
    """Add counted calls to an open period, repricing overage."""
    usage = get_usage(db, code)
    if usage["status"] != "open":
        raise StateError(f"usage period {code} is closed; its bill was issued")
    require_count(extra_calls, "extra calls", 1, 10**12)
    calls = int(usage["calls"]) + extra_calls
    excess, cents = overage(calls, int(usage["included_calls"]), int(usage["unit_price_cents"]))
    db.execute(
        "UPDATE addons_usage SET calls = ?, overage_calls = ?, overage_cents = ? WHERE id = ?",
        (calls, excess, cents, usage["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_usage.add_calls",
        "addons_usage",
        int(usage["id"]),
        {
            "code": code,
            "extra_calls": extra_calls,
            "calls": calls,
            "overage_cents": cents,
        },
    )
    return get_usage(db, code)


@mutation
def close_usage(db: Database, actor: str, code: str, on: str) -> Row:
    """Close a metering period on or after its end date."""
    usage = get_usage(db, code)
    if usage["status"] != "open":
        raise StateError(f"usage period {code} is already closed")
    day = v.parse_date(on, "close date")
    if day < date.fromisoformat(str(usage["period_end"])):
        raise ValidationError("close date must not be before the period end")
    db.execute(
        "UPDATE addons_usage SET status = 'closed', closed_on = ? WHERE id = ?",
        (day.isoformat(), usage["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_usage.close",
        "addons_usage",
        int(usage["id"]),
        {"code": code, "on": day.isoformat(), "overage_cents": usage["overage_cents"]},
    )
    return get_usage(db, code)


def usage_summary(db: Database, listing_code: str) -> Row:
    """Metered totals for one listing across its installations."""
    from linenloop.addons_listings import get_listing

    listing = get_listing(db, listing_code)
    row = db.query_one(
        "SELECT COUNT(*) AS periods, COALESCE(SUM(u.calls), 0) AS calls,"
        " COALESCE(SUM(u.overage_calls), 0) AS overage_calls,"
        " COALESCE(SUM(u.overage_cents), 0) AS overage_cents,"
        " COALESCE(SUM(CASE WHEN u.status = 'open' THEN 1 ELSE 0 END), 0)"
        "  AS open_periods"
        " FROM addons_usage u"
        " JOIN addons_installations i ON i.id = u.installation_id"
        " WHERE i.listing_id = ?",
        (listing["id"],),
    )
    result: Row = {"listing_code": listing_code}
    if row:
        result.update(row)
    return result
