"""International analytics: lanes, duty burden, customs timing, coverage.

Read-only aggregates over the operational tables, all exact: money
in USD cents, rates in basis points via the house ratio rule, day
counts from stated dates (never the wall clock). Every figure names
its population -- counted transfers are the priced, non-cancelled
ones, exactly as the compliance report defines them -- so an
analytics total and a compliance total for the same period agree.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.intl_common import ratio_bps
from linenloop.intl_countries import get_country, get_region, list_countries
from linenloop.intl_schedule import convert_window
from linenloop.intl_translations import completeness
from linenloop.plants import get_plant

_COUNTED = ("declared", "in_transit", "customs_hold", "cleared", "received", "rejected")


def _counted_marks() -> str:
    return ", ".join("?" for _ in _COUNTED)


def lane_summary(db: Database, period_start: str, period_end: str) -> list[dict[str, object]]:
    """Per-lane volumes and effective duty rate for a ship period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT oc.code AS origin_country_code, dc.code AS dest_country_code,"  # noqa: S608
        " COUNT(*) AS transfers, SUM(t.pieces) AS pieces,"
        " SUM(t.declared_cents) AS declared_cents, SUM(t.duty_cents) AS duty_cents,"
        " SUM(t.weight_grams) AS weight_grams"
        " FROM intl_transfers t"
        " JOIN intl_countries oc ON oc.id = t.origin_country_id"
        " JOIN intl_countries dc ON dc.id = t.dest_country_id"
        f" WHERE t.status IN ({_counted_marks()})"
        " AND t.ship_on BETWEEN ? AND ?"
        " GROUP BY oc.code, dc.code ORDER BY oc.code, dc.code",
        (*_COUNTED, start.isoformat(), end.isoformat()),
    )
    return [
        {
            **row,
            "effective_duty_bps": ratio_bps(int(row["duty_cents"]), int(row["declared_cents"])),
            "landed_cents": int(row["declared_cents"]) + int(row["duty_cents"]),
        }
        for row in rows
    ]


def duty_by_commodity(db: Database, period_start: str, period_end: str) -> list[dict[str, object]]:
    """Declared value and duty grouped by commodity code."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT k.code AS commodity_code, k.unit AS unit,"  # noqa: S608
        " SUM(l.quantity) AS quantity,"
        " SUM(l.declared_cents) AS declared_cents,"
        " SUM(l.duty_cents) AS duty_cents, COUNT(*) AS lines"
        " FROM intl_transfer_lines l"
        " JOIN intl_transfers t ON t.id = l.transfer_id"
        " JOIN intl_commodity_codes k ON k.id = l.commodity_id"
        f" WHERE t.status IN ({_counted_marks()})"
        " AND t.ship_on BETWEEN ? AND ?"
        " GROUP BY k.code, k.unit ORDER BY k.code",
        (*_COUNTED, start.isoformat(), end.isoformat()),
    )
    return [
        {
            **row,
            "effective_duty_bps": ratio_bps(int(row["duty_cents"]), int(row["declared_cents"])),
        }
        for row in rows
    ]


def declaration_turnaround(db: Database) -> dict[str, object]:
    """Filed-to-decided day counts over decided declarations.

    A declaration decided the day it was filed counts zero days;
    undecided declarations are counted separately, never averaged
    in as if they were instant.
    """
    rows = db.query(
        "SELECT code, status, filed_on, decided_on"
        " FROM intl_customs_declarations WHERE filed_on <> '' ORDER BY code"
    )
    decided: list[dict[str, object]] = []
    pending = 0
    for row in rows:
        if not row["decided_on"]:
            pending += 1
            continue
        days = (
            date.fromisoformat(str(row["decided_on"])) - date.fromisoformat(str(row["filed_on"]))
        ).days
        decided.append({"code": row["code"], "status": row["status"], "days": days})
    total_days = sum(cast(int, entry["days"]) for entry in decided)
    return {
        "decided": len(decided),
        "pending": pending,
        "total_days": total_days,
        "average_days_milli": (total_days * 1000 // len(decided) if decided else 0),
        "slowest": max(decided, key=lambda entry: cast(int, entry["days"])) if decided else None,
        "declarations": decided,
    }


def customs_aging(db: Database, as_of: str) -> dict[str, object]:
    """Transfers in customs states, aged from their ship date."""
    when = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT code, status, ship_on, expected_on FROM intl_transfers"
        " WHERE status IN ('declared', 'in_transit', 'customs_hold')"
        " ORDER BY ship_on, code"
    )
    aged: list[dict[str, object]] = []
    for row in rows:
        ship = date.fromisoformat(str(row["ship_on"]))
        expected = date.fromisoformat(str(row["expected_on"]))
        aged.append(
            {
                "code": row["code"],
                "status": row["status"],
                "days_since_ship": (when - ship).days,
                "days_overdue": max(0, (when - expected).days),
            }
        )
    return {
        "as_of": when.isoformat(),
        "open_transfers": len(aged),
        "held": sum(1 for entry in aged if entry["status"] == "customs_hold"),
        "overdue": sum(1 for entry in aged if cast(int, entry["days_overdue"]) > 0),
        "transfers": aged,
    }


def language_coverage(db: Database) -> dict[str, object]:
    """The full template x language approved-coverage matrix."""
    templates = db.query("SELECT code FROM intl_templates WHERE status = 'active' ORDER BY code")
    languages = db.query("SELECT code FROM intl_languages WHERE status = 'active' ORDER BY code")
    matrix: list[dict[str, object]] = []
    for template in templates:
        for language in languages:
            result = completeness(db, str(template["code"]), str(language["code"]))
            matrix.append(
                {
                    "template_code": template["code"],
                    "language_code": language["code"],
                    "completeness_bps": result["completeness_bps"],
                    "complete": result["complete"],
                }
            )
    complete_pairs = sum(1 for entry in matrix if entry["complete"])
    return {
        "pairs": len(matrix),
        "complete_pairs": complete_pairs,
        "coverage_bps": ratio_bps(complete_pairs, len(matrix)),
        "matrix": matrix,
    }


def plant_coverage(db: Database, on: str) -> dict[str, object]:
    """Which active plants hold a primary assignment on a date.

    A plant with no primary assignment that day cannot originate or
    receive a cross-border transfer, so the gap is named per plant.
    """
    when = v.parse_date(on, "coverage date")
    rows = db.query(
        "SELECT p.code AS plant_code, c.code AS country_code, a.timezone AS timezone"
        " FROM plants p"
        " LEFT JOIN intl_plant_assignments a ON a.plant_id = p.id"
        " AND a.role = 'primary' AND a.effective_from <= ?"
        " AND (a.effective_to = '' OR a.effective_to >= ?)"
        " LEFT JOIN intl_countries c ON c.id = a.country_id"
        " WHERE p.status = 'active' ORDER BY p.code",
        (when.isoformat(), when.isoformat()),
    )
    uncovered = [str(row["plant_code"]) for row in rows if not row["country_code"]]
    return {
        "on": when.isoformat(),
        "plants": rows,
        "uncovered_plants": uncovered,
        "complete": not uncovered,
    }


def weekly_window_minutes(db: Database, plant_code: str, week_start: str) -> dict[str, object]:
    """Scheduled window minutes for a plant over seven stated days.

    Durations are the converted UTC durations, so a week containing
    a DST transition honestly shows the hour gained or lost.
    """
    plant = get_plant(db, plant_code)
    first = v.parse_date(week_start, "week start")
    windows = db.query(
        "SELECT code FROM intl_delivery_windows WHERE plant_id = ?"
        " AND status = 'active' ORDER BY code",
        (plant["id"],),
    )
    days: list[dict[str, object]] = []
    total = 0
    for offset in range(7):
        day = first + timedelta(days=offset)
        minutes = 0
        scheduled = 0
        for window in windows:
            result = convert_window(db, str(window["code"]), day.isoformat())
            if result["scheduled"]:
                scheduled += 1
                minutes += cast(int, result["duration_minutes"])
        days.append({"on": day.isoformat(), "windows": scheduled, "minutes": minutes})
        total += minutes
    return {
        "plant_code": plant_code,
        "week_start": first.isoformat(),
        "total_minutes": total,
        "days": days,
    }


def tariff_timeline(
    db: Database, origin_country: str, dest_country: str, commodity: str
) -> list[Row]:
    """Every rate that has priced one lane, in effective order."""
    return db.query(
        "SELECT t.code, t.rate_bps, t.specific_cents_per_unit,"
        " t.minimum_duty_cents, t.effective_from, t.effective_to, t.source"
        " FROM intl_tariff_rates t"
        " JOIN intl_countries oc ON oc.id = t.origin_country_id"
        " JOIN intl_countries dc ON dc.id = t.dest_country_id"
        " JOIN intl_commodity_codes k ON k.id = t.commodity_id"
        " WHERE oc.code = ? AND dc.code = ? AND k.code = ?"
        " ORDER BY t.effective_from, t.code",
        (origin_country, dest_country, commodity),
    )


def plants_in_country(db: Database, country_code: str, on: str) -> list[Row]:
    """Plants assigned to a country on a date, with role and timezone."""
    country = get_country(db, country_code)
    when = v.parse_date(on, "as-of date")
    return db.query(
        "SELECT p.code AS plant_code, a.code AS assignment_code, a.role,"
        " a.timezone, a.effective_from, a.effective_to"
        " FROM intl_plant_assignments a JOIN plants p ON p.id = a.plant_id"
        " WHERE a.country_id = ? AND a.effective_from <= ?"
        " AND (a.effective_to = '' OR a.effective_to >= ?)"
        " ORDER BY p.code, a.role",
        (country["id"], when.isoformat(), when.isoformat()),
    )


def region_summary(db: Database, region_code: str) -> dict[str, object]:
    """A region with its countries and live assignment count."""
    region = get_region(db, region_code)
    countries = list_countries(db, region_code=region_code)
    live = db.query_one(
        "SELECT COUNT(*) AS n FROM intl_plant_assignments a"
        " JOIN intl_countries c ON c.id = a.country_id"
        " WHERE c.region_id = ? AND a.status = 'active'",
        (region["id"],),
    )
    return {
        "code": region_code,
        "name": region["name"],
        "countries": [str(country["code"]) for country in countries],
        "active_assignments": int(live["n"]) if live else 0,
    }
