"""Locker occupancy and round variance reports.

Occupancy is floored basis points of assigned over usable lockers
(available + assigned); out-of-service and retired lockers are
excluded from the denominator and reported beside it, so a bank
cannot look well-used merely because half of it is broken.
"""

from __future__ import annotations

from linenloop import workwear_common as w
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.locker_banks import get_bank
from linenloop.sites import get_site


def _occupancy_row(scope: Row, counts: dict[str, int]) -> Row:
    usable = counts.get("available", 0) + counts.get("assigned", 0)
    return {
        **scope,
        "lockers": sum(counts.values()),
        "available": counts.get("available", 0),
        "assigned": counts.get("assigned", 0),
        "out_of_service": counts.get("out_of_service", 0),
        "retired": counts.get("retired", 0),
        "occupancy_bps": w.bps_of(counts.get("assigned", 0), usable) if usable else None,
    }


def bank_occupancy(db: Database, bank_code: str) -> Row:
    bank = get_bank(db, bank_code)
    rows = db.query(
        "SELECT status, compartment_kind, COUNT(*) AS n FROM lockers"
        " WHERE bank_id = ? GROUP BY status, compartment_kind",
        (bank["id"],),
    )
    counts: dict[str, int] = {}
    by_kind: dict[str, dict[str, int]] = {}
    for row in rows:
        counts[str(row["status"])] = counts.get(str(row["status"]), 0) + int(row["n"])
        kind_counts = by_kind.setdefault(str(row["compartment_kind"]), {})
        kind_counts[str(row["status"])] = int(row["n"])
    result = _occupancy_row(
        {
            "bank_code": bank_code,
            "customer_code": bank["customer_code"],
            "site_code": bank["site_code"],
        },
        counts,
    )
    result["by_kind"] = [
        _occupancy_row({"compartment_kind": kind}, by_kind[kind]) for kind in sorted(by_kind)
    ]
    return result


def site_occupancy(db: Database, customer_code: str, site_code: str) -> Row:
    """Occupancy across every bank at a site, with per-bank rows."""
    get_customer(db, customer_code)
    site = get_site(db, customer_code, site_code)
    banks = db.query("SELECT code FROM locker_banks WHERE site_id = ? ORDER BY code", (site["id"],))
    per_bank = [bank_occupancy(db, str(bank["code"])) for bank in banks]
    counts = {
        status: sum(int(row[status]) for row in per_bank)
        for status in ("available", "assigned", "out_of_service", "retired")
    }
    result = _occupancy_row({"customer_code": customer_code, "site_code": site_code}, counts)
    result["banks"] = per_bank
    return result


def round_variance(
    db: Database, customer_code: str, period_start: str, period_end: str
) -> list[Row]:
    """Planned versus actual pieces per round kind over a period.

    Only completed rounds count: a half-done round's variance is
    not yet a fact. Skipped lines are counted, not hidden in the
    planned total.
    """
    start = w.parse_day(period_start, "period start")
    end = w.parse_day(period_end, "period end")
    w.check_date_order(start, end, "period start", "period end")
    get_customer(db, customer_code)
    return db.query(
        "SELECT rl.kind, COUNT(*) AS lines,"
        " SUM(CASE WHEN rl.status = 'skipped' THEN 1 ELSE 0 END) AS skipped,"
        " COALESCE(SUM(CASE WHEN rl.status = 'done'"
        "   THEN rl.planned_pieces ELSE 0 END), 0) AS planned_pieces,"
        " COALESCE(SUM(rl.actual_pieces), 0) AS actual_pieces,"
        " COALESCE(SUM(rl.actual_pieces), 0)"
        "   - COALESCE(SUM(CASE WHEN rl.status = 'done'"
        "       THEN rl.planned_pieces ELSE 0 END), 0) AS variance"
        " FROM collection_round_lines rl"
        " JOIN collection_rounds r ON r.id = rl.round_id"
        " JOIN customers cu ON cu.id = r.customer_id"
        " WHERE cu.code = ? AND r.status = 'completed'"
        " AND r.scheduled_on BETWEEN ? AND ?"
        " GROUP BY rl.kind ORDER BY rl.kind",
        (customer_code, start.isoformat(), end.isoformat()),
    )
