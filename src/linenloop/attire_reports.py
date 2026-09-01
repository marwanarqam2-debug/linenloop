"""Utilisation and revenue reporting for the hire rail.

The counter's two questions are "what earns?" and "what sits?".
Utilisation reports per garment or per category over an explicit
period: hire days clipped to the period (a booking straddling the
boundary counts only its days inside), revenue from bookings that
started in the period, and utilisation in basis points against
the period length with the denominator beside it, because a rate
without its base is a rumour. Ensemble hires credit each piece
with its days but credit revenue once, to the ensemble's category,
so category revenue reconciles to booking revenue exactly instead
of multiplying by piece count. Late and damage charges are
reported separately from hire revenue: they are compensation, not
sales, and mixing them flatters the rail.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_bookings import booking_garment_ids
from linenloop.attire_common import CATEGORIES, ratio_bps
from linenloop.db import Database, Row
from linenloop.errors import StateError, ValidationError

GROUPINGS = ("garment", "category")
_EARNING_STATUSES = ("dispatched", "returned", "settled")


def _period(period_start: str, period_end: str) -> tuple[date, date, int]:
    starts = v.parse_date(period_start, "period start")
    ends = v.parse_date(period_end, "period end")
    if ends < starts:
        raise ValidationError("period end must not be before period start")
    return starts, ends, (ends - starts).days + 1


def _clipped_days(booking: Row, starts: date, ends: date) -> int:
    hire_start = date.fromisoformat(str(booking["starts_on"]))
    hire_end = date.fromisoformat(str(booking["ends_on"]))
    overlap_start = max(hire_start, starts)
    overlap_end = min(hire_end, ends)
    return max(0, (overlap_end - overlap_start).days + 1)


def _earning_bookings(db: Database) -> list[Row]:
    marks = ", ".join("?" for _ in _EARNING_STATUSES)
    return db.query(
        f"SELECT * FROM attire_bookings WHERE status IN ({marks})",  # noqa: S608
        _EARNING_STATUSES,
    )


def utilisation_report(
    db: Database, period_start: str, period_end: str, group_by: str = "category"
) -> list[Row]:
    """Hire days, revenue and utilisation per garment or category."""
    grouping = v.require_choice(group_by, GROUPINGS, "group by")
    starts, ends, period_days = _period(period_start, period_end)
    garments = db.query("SELECT * FROM attire_garments ORDER BY code")
    by_id = {int(g["id"]): g for g in garments}
    buckets: dict[str, Row] = {}
    if grouping == "category":
        for cat in CATEGORIES:
            buckets[cat] = {
                "group": cat,
                "garments": sum(1 for g in garments if g["category"] == cat),
                "hires": 0,
                "hire_days": 0,
                "revenue_cents": 0,
                "charges_cents": 0,
            }
    else:
        for garment in garments:
            buckets[str(garment["code"])] = {
                "group": garment["code"],
                "category": garment["category"],
                "garments": 1,
                "hires": 0,
                "hire_days": 0,
                "revenue_cents": 0,
                "charges_cents": 0,
            }
    for booking in _earning_bookings(db):
        days = _clipped_days(booking, starts, ends)
        started_in_period = starts <= date.fromisoformat(str(booking["starts_on"])) <= ends
        if days == 0 and not started_in_period:
            continue
        piece_ids = booking_garment_ids(db, booking)
        if grouping == "garment":
            for garment_id in piece_ids:
                bucket = buckets[str(by_id[garment_id]["code"])]
                bucket["hires"] = int(bucket["hires"]) + 1
                bucket["hire_days"] = int(bucket["hire_days"]) + days
                if started_in_period and booking["garment_id"] is not None:
                    bucket["revenue_cents"] = int(bucket["revenue_cents"]) + int(
                        booking["net_cents"]
                    )
                    bucket["charges_cents"] = int(bucket["charges_cents"]) + int(
                        booking["charges_cents"]
                    )
        else:
            # Days credit every piece's category; money credits once,
            # to the booked target's category, so totals reconcile.
            for garment_id in piece_ids:
                bucket = buckets[str(by_id[garment_id]["category"])]
                bucket["hire_days"] = int(bucket["hire_days"]) + days
            if booking["garment_id"] is not None:
                target_category = str(by_id[int(booking["garment_id"])]["category"])
            else:
                ensemble = db.query_one(
                    "SELECT category FROM attire_ensembles WHERE id = ?",
                    (booking["ensemble_id"],),
                )
                if ensemble is None:
                    raise StateError("booking ensemble vanished")
                target_category = str(ensemble["category"])
            bucket = buckets[target_category]
            bucket["hires"] = int(bucket["hires"]) + 1
            if started_in_period:
                bucket["revenue_cents"] = int(bucket["revenue_cents"]) + int(booking["net_cents"])
                bucket["charges_cents"] = int(bucket["charges_cents"]) + int(
                    booking["charges_cents"]
                )
    result: list[Row] = []
    for bucket in buckets.values():
        capacity_days = int(bucket["garments"]) * period_days
        bucket["period_days"] = period_days
        bucket["capacity_days"] = capacity_days
        bucket["utilisation_bps"] = ratio_bps(int(bucket["hire_days"]), capacity_days)
        result.append(bucket)
    return result


def revenue_report(db: Database, period_start: str, period_end: str) -> Row:
    """One period digest: hire revenue, charges, deposits held."""
    starts, ends, period_days = _period(period_start, period_end)
    bookings = [
        b
        for b in _earning_bookings(db)
        if starts <= date.fromisoformat(str(b["starts_on"])) <= ends
    ]
    deposits = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'held' THEN amount_cents"
        " WHEN kind IN ('applied', 'refunded', 'forfeited') THEN -amount_cents"
        " ELSE 0 END), 0) AS outstanding,"
        " COALESCE(SUM(CASE WHEN kind = 'forfeited' THEN amount_cents ELSE 0 END), 0)"
        " AS forfeited FROM attire_deposit_entries"
    )
    if deposits is None:
        raise StateError("aggregate query returned no row")
    members = db.query_one(
        "SELECT COALESCE(SUM(credits_balance_cents), 0) AS credits_outstanding"
        " FROM attire_members WHERE status = 'active'"
    )
    if members is None:
        raise StateError("aggregate query returned no row")
    return {
        "period_start": starts.isoformat(),
        "period_end": ends.isoformat(),
        "period_days": period_days,
        "hires": len(bookings),
        "hire_days": sum(int(b["hire_days"]) for b in bookings),
        "gross_cents": sum(int(b["gross_cents"]) for b in bookings),
        "discount_cents": sum(int(b["discount_cents"]) for b in bookings),
        "credits_used_cents": sum(int(b["credits_used_cents"]) for b in bookings),
        "revenue_cents": sum(int(b["net_cents"]) for b in bookings),
        "late_fee_cents": sum(int(b["late_fee_cents"]) for b in bookings),
        "charges_cents": sum(int(b["charges_cents"]) for b in bookings),
        "extra_due_cents": sum(int(b["extra_due_cents"]) for b in bookings),
        "deposits_outstanding_cents": int(deposits["outstanding"]),
        "deposits_forfeited_cents": int(deposits["forfeited"]),
        "member_credits_outstanding_cents": int(members["credits_outstanding"]),
        "by_category": utilisation_report(db, period_start, period_end, "category"),
    }


def late_report(db: Database, as_of: str) -> list[Row]:
    """Dispatched hires already past their end date, fees accruing."""
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        "SELECT code, customer, starts_on, ends_on, dispatched_on, replacement_cents"
        " FROM attire_bookings WHERE status = 'dispatched' AND ends_on < ?"
        " ORDER BY ends_on, code",
        (day.isoformat(),),
    )
    from linenloop.attire_common import late_fee_cents

    for row in rows:
        late_days = (day - date.fromisoformat(str(row["ends_on"]))).days
        row["late_days"] = late_days
        row["accrued_late_fee_cents"] = late_fee_cents(late_days, int(row["replacement_cents"]))
    return rows
