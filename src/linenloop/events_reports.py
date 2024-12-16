"""Events overview: the period in one reconciling answer.

Bookings starting in the period, by status; rental, damage, loss
and late-fee cents; deposit exposure still held; pieces delivered,
lost and damaged with loss and damage rates in basis points;
missed and late windows; towel profiles whose required depth for
the period's last day exceeds par. Every figure is an aggregate
over the same rows the domain wrote, so the overview reconciles
with the bookings it summarises -- and ``has_issues`` is the
negative answer while anything needs an operator.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.db import Database
from linenloop.events_common import moment_text, parse_moment, ratio_bps, require_span
from linenloop.events_towels import list_towel_profiles, towel_depth
from linenloop.events_venues import get_venue


def events_overview(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    start, end = require_span(period_start, period_end, "period")
    start_text, end_text = moment_text(start), moment_text(end)
    by_status = db.query(
        "SELECT status, COUNT(*) AS n FROM events_bookings"
        " WHERE starts_at >= ? AND starts_at < ? GROUP BY status ORDER BY status",
        (start_text, end_text),
    )
    money = db.query_one(
        "SELECT COALESCE(SUM(rental_total_cents), 0) AS rental,"
        " COALESCE(SUM(damage_charges_cents), 0) AS damage,"
        " COALESCE(SUM(loss_charges_cents), 0) AS loss,"
        " COALESCE(SUM(late_fees_cents), 0) AS late,"
        " COALESCE(SUM(deposit_held_cents), 0) AS held,"
        " COALESCE(SUM(deposit_forfeited_cents), 0) AS forfeited,"
        " COALESCE(SUM(deposit_released_cents), 0) AS released,"
        " COALESCE(SUM(expected_attendance), 0) AS attendance"
        " FROM events_bookings WHERE starts_at >= ? AND starts_at < ?"
        " AND status <> 'cancelled'",
        (start_text, end_text),
    )
    pieces = db.query_one(
        "SELECT COALESCE(SUM(l.planned_qty), 0) AS planned,"
        " COALESCE(SUM(l.delivered_qty), 0) AS delivered,"
        " COALESCE(SUM(l.lost_qty), 0) AS lost,"
        " COALESCE(SUM(l.damaged_minor_qty + l.damaged_major_qty), 0) AS damaged,"
        " COALESCE(SUM(l.returned_good_qty), 0) AS returned_good"
        " FROM events_booking_lines l JOIN events_bookings b ON b.id = l.booking_id"
        " WHERE b.starts_at >= ? AND b.starts_at < ? AND b.status <> 'cancelled'",
        (start_text, end_text),
    )
    windows = db.query_one(
        "SELECT COALESCE(SUM(w.status = 'missed'), 0) AS missed,"
        " COALESCE(SUM(w.late_minutes > 0), 0) AS late,"
        " COALESCE(SUM(w.late_fee_cents), 0) AS late_fees"
        " FROM events_windows w JOIN events_bookings b ON b.id = w.booking_id"
        " WHERE b.starts_at >= ? AND b.starts_at < ?",
        (start_text, end_text),
    )
    venues = db.query(
        "SELECT v.code AS venue_code, v.kind AS venue_kind, COUNT(b.id) AS bookings,"
        " COALESCE(SUM(b.rental_total_cents), 0) AS rental_cents,"
        " COALESCE(SUM(b.deposit_held_cents), 0) AS deposit_held_cents"
        " FROM events_venues v LEFT JOIN events_bookings b ON b.venue_id = v.id"
        " AND b.starts_at >= ? AND b.starts_at < ? AND b.status <> 'cancelled'"
        " GROUP BY v.id ORDER BY v.code",
        (start_text, end_text),
    )
    money = money or {}
    pieces = pieces or {}
    windows = windows or {}
    delivered = int(pieces.get("delivered", 0))
    towel_shortfalls: list[dict[str, object]] = []
    for profile in list_towel_profiles(db):
        if profile["status"] != "active":
            continue
        depth = towel_depth(db, str(profile["code"]), end.date().isoformat())
        if depth["has_shortfall"]:
            towel_shortfalls.append(
                {
                    "profile_code": profile["code"],
                    "venue_code": profile["venue_code"],
                    "required_depth": depth["required_depth"],
                    "par_stock": depth["par_stock"],
                    "shortfall": depth["shortfall"],
                }
            )
    collected_unsettled = db.query_one(
        "SELECT COUNT(*) AS n FROM events_bookings"
        " WHERE status = 'collected' AND starts_at >= ? AND starts_at < ?",
        (start_text, end_text),
    )
    unsettled = int(collected_unsettled["n"]) if collected_unsettled else 0
    return {
        "period_start": start_text,
        "period_end": end_text,
        "bookings_by_status": {str(r["status"]): int(r["n"]) for r in by_status},
        "expected_attendance": int(money.get("attendance", 0)),
        "rental_total_cents": int(money.get("rental", 0)),
        "damage_charges_cents": int(money.get("damage", 0)),
        "loss_charges_cents": int(money.get("loss", 0)),
        "late_fees_cents": int(money.get("late", 0)),
        "deposit_held_cents": int(money.get("held", 0)),
        "deposit_forfeited_cents": int(money.get("forfeited", 0)),
        "deposit_released_cents": int(money.get("released", 0)),
        "pieces_planned": int(pieces.get("planned", 0)),
        "pieces_delivered": delivered,
        "pieces_lost": int(pieces.get("lost", 0)),
        "pieces_damaged": int(pieces.get("damaged", 0)),
        "pieces_returned_good": int(pieces.get("returned_good", 0)),
        "loss_rate_bps": ratio_bps(int(pieces.get("lost", 0)), delivered),
        "damage_rate_bps": ratio_bps(int(pieces.get("damaged", 0)), delivered),
        "windows_missed": int(windows.get("missed", 0)),
        "windows_late": int(windows.get("late", 0)),
        "window_late_fees_cents": int(windows.get("late_fees", 0)),
        "collected_unsettled": unsettled,
        "venues": venues,
        "towel_shortfalls": towel_shortfalls,
        "has_issues": bool(int(windows.get("missed", 0)) or towel_shortfalls or unsettled),
    }


def venue_utilisation(
    db: Database, venue_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Booked minutes against period minutes for one venue, in bps."""
    venue = get_venue(db, venue_code)
    start, end = require_span(period_start, period_end, "period")
    rows = db.query(
        "SELECT starts_at, ends_at FROM events_bookings WHERE venue_id = ?"
        " AND status IN ('confirmed','delivered','in_progress','collected','settled')"
        " AND starts_at < ? AND ? < ends_at",
        (venue["id"], moment_text(end), moment_text(start)),
    )
    booked_minutes = 0
    for row in rows:
        span_start = max(parse_moment(str(row["starts_at"]), "start"), start)
        span_end = min(parse_moment(str(row["ends_at"]), "end"), end)
        booked_minutes += int((span_end - span_start).total_seconds() // 60)
    period_minutes = int((end - start).total_seconds() // 60)
    v.require_int(period_minutes, "period minutes", minimum=1)
    return {
        "venue_code": venue_code,
        "period_start": moment_text(start),
        "period_end": moment_text(end),
        "live_bookings": len(rows),
        "booked_minutes": booked_minutes,
        "period_minutes": period_minutes,
        "utilisation_bps": ratio_bps(booked_minutes, period_minutes),
    }


def harm_by_item(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    """Loss and damage by item across bookings starting in a period.

    The purchasing question behind the grading: which linen types
    events actually destroy, at what rate, and for how many cents.
    Rates are basis points of delivered pieces; charges are the
    exact graded cents the booking lines carry.
    """
    start, end = require_span(period_start, period_end, "period")
    rows = db.query(
        "SELECT i.code AS item_code, i.category AS item_category,"
        " SUM(l.delivered_qty) AS delivered, SUM(l.lost_qty) AS lost,"
        " SUM(l.damaged_minor_qty) AS damaged_minor,"
        " SUM(l.damaged_major_qty) AS damaged_major,"
        " SUM(l.returned_good_qty) AS returned_good,"
        " SUM(l.charges_cents) AS charges_cents"
        " FROM events_booking_lines l"
        " JOIN events_bookings b ON b.id = l.booking_id"
        " JOIN items i ON i.id = l.item_id"
        " WHERE b.starts_at >= ? AND b.starts_at < ? AND b.status <> 'cancelled'"
        " GROUP BY i.id ORDER BY charges_cents DESC, i.code",
        (moment_text(start), moment_text(end)),
    )
    items: list[dict[str, object]] = []
    for row in rows:
        delivered = int(row["delivered"])
        damaged = int(row["damaged_minor"]) + int(row["damaged_major"])
        items.append(
            {
                "item_code": row["item_code"],
                "item_category": row["item_category"],
                "delivered": delivered,
                "lost": int(row["lost"]),
                "damaged_minor": int(row["damaged_minor"]),
                "damaged_major": int(row["damaged_major"]),
                "returned_good": int(row["returned_good"]),
                "charges_cents": int(row["charges_cents"]),
                "loss_rate_bps": ratio_bps(int(row["lost"]), delivered),
                "damage_rate_bps": ratio_bps(damaged, delivered),
            }
        )
    total_charges = sum(cast("int", item["charges_cents"]) for item in items)
    return {
        "period_start": moment_text(start),
        "period_end": moment_text(end),
        "items": items,
        "total_charges_cents": total_charges,
        "has_harm": total_charges > 0,
    }
