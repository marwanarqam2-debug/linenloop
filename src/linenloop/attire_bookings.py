"""Hire bookings: reservation, conflict detection, the snapshot.

A booking reserves one garment or one whole ensemble for an
inclusive date range at a price snapshotted from the quote --
base, peak uplift, member discount, credits spent, net, deposit
due -- so later rate, tier or season changes never reprice a hire
already promised. Conflict detection is the heart of the counter:
no garment may be promised twice, where "promised" includes the
cleaning buffer after each hire and every piece of an ensemble, so
booking the pirate coat alone collides with booking the pirate.
Confirmation, dispatch, return and cancellation live in
:mod:`linenloop.attire_lifecycle`; settlement lives in
:mod:`linenloop.attire_deposits`, where the deposit ledger is
reconciled against late and damage charges.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_common import party_code, ranges_conflict
from linenloop.attire_ensembles import ensemble_buffer_days, ensemble_pieces, get_ensemble
from linenloop.attire_garments import get_garment
from linenloop.attire_members import get_member, spend_credits
from linenloop.attire_seasons import applicable_season, quote_hire
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

BOOKING_STATUSES = (
    "reserved",
    "confirmed",
    "dispatched",
    "returned",
    "settled",
    "cancelled",
    "no_show",
)
BOOKING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reserved": ("confirmed", "cancelled"),
    "confirmed": ("dispatched", "cancelled", "no_show"),
    "dispatched": ("returned",),
    "returned": ("settled",),
    "settled": (),
    "cancelled": (),
    "no_show": (),
}
_SELECT = (
    "SELECT x.*, g.code AS garment_code, e.code AS ensemble_code,"
    " m.code AS member_code, s.code AS season_code FROM attire_bookings x"
    " LEFT JOIN attire_garments g ON g.id = x.garment_id"
    " LEFT JOIN attire_ensembles e ON e.id = x.ensemble_id"
    " LEFT JOIN attire_members m ON m.id = x.member_id"
    " LEFT JOIN attire_seasons s ON s.id = x.season_id"
)


def get_booking(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "booking")


def list_bookings(
    db: Database,
    status: str | None = None,
    customer: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BOOKING_STATUSES)
    cust = party_code(customer, "customer code") if customer else None
    return list_select(
        db, _SELECT, "x.starts_on, x.code", limit, ("x.status", cleaned), ("x.customer", cust)
    )


def booking_garment_ids(db: Database, booking: Row) -> list[int]:
    """Every physical piece a booking promises, ensemble expanded."""
    if booking["garment_id"] is not None:
        return [int(booking["garment_id"])]
    return [int(p["garment_id"]) for p in ensemble_pieces(db, int(booking["ensemble_id"]))]


def deposit_totals(db: Database, booking_id: int) -> dict[str, int]:
    """Ledger totals by kind plus the derived balance, never stored."""
    rows = db.query(
        "SELECT kind, COALESCE(SUM(amount_cents), 0) AS total"
        " FROM attire_deposit_entries WHERE booking_id = ? GROUP BY kind",
        (booking_id,),
    )
    totals = {"held": 0, "applied": 0, "refunded": 0, "forfeited": 0}
    for row in rows:
        totals[str(row["kind"])] = int(row["total"])
    totals["balance"] = (
        totals["held"] - totals["applied"] - totals["refunded"] - totals["forfeited"]
    )
    return totals


def booking_detail(db: Database, code: str) -> Row:
    booking = get_booking(db, code)
    totals = deposit_totals(db, int(booking["id"]))
    booking.update({f"deposit_{kind}_cents": amount for kind, amount in totals.items()})
    booking["damage"] = db.query(
        "SELECT d.code, d.grade, d.status, d.charge_cents, g.code AS garment_code"
        " FROM attire_damage d JOIN attire_garments g ON g.id = d.garment_id"
        " WHERE d.booking_id = ? ORDER BY d.code",
        (booking["id"],),
    )
    booking["cleaning"] = db.query(
        "SELECT code, status, due_on FROM attire_cleaning WHERE booking_id = ? ORDER BY code",
        (booking["id"],),
    )
    return booking


def _require_no_conflict(
    db: Database, garment_ids: list[int], starts: date, ends: date, buffer_days: int
) -> None:
    """Refuse a double-booking, cleaning buffers included."""
    open_bookings = db.query(
        "SELECT * FROM attire_bookings WHERE status IN ('reserved', 'confirmed', 'dispatched')"
    )
    wanted = set(garment_ids)
    for other in open_bookings:
        if not wanted.intersection(booking_garment_ids(db, other)):
            continue
        if ranges_conflict(
            starts,
            ends,
            buffer_days,
            date.fromisoformat(str(other["starts_on"])),
            date.fromisoformat(str(other["ends_on"])),
            int(other["buffer_days"]),
        ):
            raise ConflictError(
                f"garment already promised by booking {other['code']}"
                f" {other['starts_on']} to {other['ends_on']}"
                f" plus {other['buffer_days']} cleaning day(s)"
            )


@mutation
def add_booking(
    db: Database,
    actor: str,
    code: str,
    customer: str,
    starts_on: str,
    ends_on: str,
    *,
    garment_code: str = "",
    ensemble_code: str = "",
    member_code: str = "",
    credits_requested_cents: int = 0,
) -> Row:
    """Reserve a garment or ensemble at the quoted price, exactly."""
    code = v.require_code(code, "booking code")
    cust = party_code(customer, "customer code")
    quote = quote_hire(
        db,
        starts_on,
        ends_on,
        garment_code=garment_code,
        ensemble_code=ensemble_code,
        member_code=member_code,
        credits_requested_cents=credits_requested_cents,
    )
    starts = date.fromisoformat(str(quote["starts_on"]))
    ends = date.fromisoformat(str(quote["ends_on"]))
    garment_id: int | None = None
    ensemble_id: int | None = None
    if garment_code:
        garment = get_garment(db, garment_code)
        garment_id = int(garment["id"])
        garment_ids = [garment_id]
        buffer_days = int(garment["cleaning_buffer_days"])
    else:
        ensemble = get_ensemble(db, ensemble_code)
        ensemble_id = int(ensemble["id"])
        garment_ids = [int(p["garment_id"]) for p in ensemble_pieces(db, ensemble_id)]
        buffer_days = ensemble_buffer_days(db, ensemble_id)
    _require_no_conflict(db, garment_ids, starts, ends, buffer_days)
    member_id = int(get_member(db, member_code)["id"]) if member_code else None
    season = applicable_season(db, str(quote["category"]), starts)
    create_coded(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        {
            "code": code,
            "customer": cust,
            "member_id": member_id,
            "garment_id": garment_id,
            "ensemble_id": ensemble_id,
            "season_id": int(season["id"]) if season else None,
            "starts_on": quote["starts_on"],
            "ends_on": quote["ends_on"],
            "hire_days": quote["days"],
            "daily_rate_cents": quote["daily_rate_cents"],
            "replacement_cents": quote["replacement_cents"],
            "buffer_days": buffer_days,
            "base_cents": quote["base_cents"],
            "uplift_bps": quote["uplift_bps"],
            "uplift_cents": quote["uplift_cents"],
            "gross_cents": quote["gross_cents"],
            "discount_bps": quote["discount_bps"],
            "discount_cents": quote["discount_cents"],
            "credits_used_cents": quote["credits_used_cents"],
            "net_cents": quote["net_cents"],
            "deposit_cents": quote["deposit_cents"],
            "created_by": actor,
            "created_at": stamp(),
        },
        detail={
            "code": code,
            "net_cents": quote["net_cents"],
            "deposit_cents": quote["deposit_cents"],
        },
    )
    if member_id is not None:
        spend_credits(db, member_id, int(quote["credits_used_cents"]))
    return booking_detail(db, code)
