"""Trolley fleet reporting: census, book value, overdue assets.

The census counts the fleet by kind, status and location kind and
values it at straight-line book value on a stated date, with lost
assets valued separately because that is money walking around
unaccounted for. Maintenance due is computed from each trolley's
service interval. The overdue list names trolleys at customers
longer than a stated number of days, plus every lost trolley;
either makes it a negative answer.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import supply_common as sc
from linenloop import trolleys
from linenloop import validation as v
from linenloop.db import Database, Row


def census(db: Database, as_of: str) -> dict[str, Any]:
    day = v.parse_date(as_of, "as of")
    fleet = trolleys.list_trolleys(db, limit=10000)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    by_location: dict[str, int] = {}
    book = 0
    lost_book = 0
    maintenance_due: list[Row] = []
    for trolley in fleet:
        by_status[str(trolley["status"])] = by_status.get(str(trolley["status"]), 0) + 1
        by_kind[str(trolley["kind"])] = by_kind.get(str(trolley["kind"]), 0) + 1
        location = str(trolley["location_kind"])
        by_location[location] = by_location.get(location, 0) + 1
        value = trolleys.book_value_cents(trolley, day)
        if trolley["status"] != "retired":
            book += value
        if trolley["status"] == "lost":
            lost_book += value
        if trolley["status"] not in ("lost", "retired", "maintenance"):
            due = v.parse_date(str(trolley["last_service_on"]), "last service on") + timedelta(
                days=int(trolley["service_interval_days"])
            )
            if due <= day:
                maintenance_due.append(
                    {
                        "code": trolley["code"],
                        "kind": trolley["kind"],
                        "status": trolley["status"],
                        "last_service_on": trolley["last_service_on"],
                        "due_on": due.isoformat(),
                        "days_overdue": (day - due).days,
                    }
                )
    return {
        "as_of": day.isoformat(),
        "total": len(fleet),
        "by_status": by_status,
        "by_kind": by_kind,
        "by_location": by_location,
        "book_value_cents": book,
        "lost_book_value_cents": lost_book,
        "writeoff_cents": sum(int(row["writeoff_cents"]) for row in fleet),
        "maintenance_due": maintenance_due,
    }


def overdue(db: Database, as_of: str, days: int) -> list[Row]:
    moment = sc.parse_moment(as_of, "as of")
    threshold = sc.require_quantity(days, "days", 0, 3650)
    rows: list[Row] = []
    for trolley in trolleys.list_trolleys(db, limit=10000):
        if trolley["status"] == "lost":
            lost_at = sc.parse_moment(str(trolley["lost_at"]), "lost at")
            rows.append(
                {
                    "code": trolley["code"],
                    "kind": trolley["kind"],
                    "status": "lost",
                    "location": "unknown",
                    "days_out": sc.minutes_between(lost_at, moment) // (60 * 24),
                    "book_value_cents": trolleys.book_value_cents(trolley, moment.date()),
                }
            )
        elif trolley["status"] == "at_customer":
            seen = sc.parse_moment(str(trolley["last_seen_at"]), "last seen at")
            days_out = sc.minutes_between(seen, moment) // (60 * 24)
            if days_out > threshold:
                rows.append(
                    {
                        "code": trolley["code"],
                        "kind": trolley["kind"],
                        "status": "at_customer",
                        "location": trolley["location_customer_code"],
                        "days_out": days_out,
                        "book_value_cents": trolleys.book_value_cents(trolley, moment.date()),
                    }
                )
    return sorted(rows, key=lambda row: (-int(row["days_out"]), str(row["code"])))
