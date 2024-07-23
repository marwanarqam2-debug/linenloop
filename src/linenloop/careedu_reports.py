"""Care & education reports: occupancy, segregation, liability, ageing.

Reports read the same derived figures the domain writes -- credit
balances from the ledger, pieces outstanding from handovers -- so a
report can never disagree with the records it summarises. Ratios are
basis points via :mod:`linenloop.arithmetic`; money stays cents.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import fetch_institution, ratio_bps
from linenloop.careedu_credits import liability_cents
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.records import sum_query


def institution_summary(db: Database, institution_code: str, as_of: str) -> dict[str, object]:
    """One institution at a glance: people, open work, money, property."""
    institution = fetch_institution(db, institution_code)
    day = v.parse_date(as_of, "as-of date")
    iid = int(institution["id"])

    def count(sql: str, *params: object) -> int:
        return sum_query(db, sql, params)

    active_people = count(
        "SELECT COUNT(*) AS total FROM careedu_people WHERE institution_id = ?"
        " AND status = 'active'",
        iid,
    )
    capacity = count(
        "SELECT COALESCE(SUM(capacity_people), 0) AS total FROM careedu_houses"
        " WHERE institution_id = ? AND status = 'active'",
        iid,
    )
    open_collections = count(
        "SELECT COUNT(*) AS total FROM careedu_collections WHERE institution_id = ?"
        " AND status NOT IN ('returned', 'cancelled')",
        iid,
    )
    overdue = count(
        "SELECT COUNT(*) AS total FROM careedu_collections WHERE institution_id = ?"
        " AND status NOT IN ('returned', 'cancelled') AND due_on < ?",
        iid,
        day.isoformat(),
    )
    held_lost = count(
        "SELECT COUNT(*) AS total FROM careedu_lost_property WHERE institution_id = ?"
        " AND status = 'held'",
        iid,
    )
    retention_due = count(
        "SELECT COUNT(*) AS total FROM careedu_lost_property WHERE institution_id = ?"
        " AND status = 'held' AND retention_until <= ?",
        iid,
        day.isoformat(),
    )
    open_person = count(
        "SELECT COALESCE(SUM(person_cents), 0) AS total FROM careedu_charges"
        " WHERE institution_id = ? AND status = 'open'",
        iid,
    )
    open_institution = count(
        "SELECT COALESCE(SUM(institution_cents), 0) AS total FROM careedu_charges"
        " WHERE institution_id = ? AND status = 'open'",
        iid,
    )
    return {
        "institution_code": institution_code,
        "kind": str(institution["kind"]),
        "as_of": day.isoformat(),
        "active_people": active_people,
        "house_capacity": capacity,
        "occupancy_bps": ratio_bps(active_people, capacity),
        "open_collections": open_collections,
        "overdue_collections": overdue,
        "held_lost_property": held_lost,
        "retention_due": retention_due,
        "open_person_cents": open_person,
        "open_institution_cents": open_institution,
        "needs_attention": overdue > 0 or retention_due > 0,
    }


def segregation_summary(
    db: Database, institution_code: str, period_start: str, period_end: str
) -> list[Row]:
    """Collections by stream in a period: counts, pieces, weight, share."""
    institution = fetch_institution(db, institution_code)
    starts = v.parse_date(period_start, "period start")
    ends = v.parse_date(period_end, "period end")
    if ends < starts:
        raise ValidationError("period end must not be before period start")
    rows = db.query(
        "SELECT segregation, COUNT(*) AS collections, SUM(pieces) AS pieces,"
        " SUM(weight_grams) AS weight_grams FROM careedu_collections"
        " WHERE institution_id = ? AND status <> 'cancelled'"
        " AND collected_on BETWEEN ? AND ? GROUP BY segregation ORDER BY segregation",
        (institution["id"], starts.isoformat(), ends.isoformat()),
    )
    total_pieces = sum(int(r["pieces"]) for r in rows)
    for row in rows:
        row["piece_share_bps"] = ratio_bps(int(row["pieces"]), total_pieces)
    return rows


def credit_liability(db: Database, institution_code: str) -> dict[str, object]:
    """Unused student credits at one institution, valued exactly per plan."""
    institution = fetch_institution(db, institution_code)
    rows = db.query(
        "SELECT pl.code AS plan_code, pl.price_cents, pl.credits_per_period,"
        " COUNT(DISTINCT s.id) AS subscriptions,"
        " COALESCE(SUM(l.credits), 0) AS credit_balance"
        " FROM careedu_plans pl"
        " LEFT JOIN careedu_subscriptions s ON s.plan_id = pl.id"
        " AND s.status IN ('active', 'paused')"
        " LEFT JOIN careedu_credit_ledger l ON l.subscription_id = s.id"
        " WHERE pl.institution_id = ? GROUP BY pl.code, pl.price_cents,"
        " pl.credits_per_period ORDER BY pl.code",
        (institution["id"],),
    )
    total_cents = 0
    for row in rows:
        row["liability_cents"] = liability_cents(int(row["credit_balance"]), row)
        total_cents += int(row["liability_cents"])
    return {
        "institution_code": institution_code,
        "plans": rows,
        "total_liability_cents": total_cents,
        "total_credits": sum(int(r["credit_balance"]) for r in rows),
    }


def garment_census(db: Database, institution_code: str) -> dict[str, object]:
    """Named garments by status, with replacement value at risk in laundry."""
    institution = fetch_institution(db, institution_code)
    rows = db.query(
        "SELECT g.status, COUNT(*) AS garments,"
        " SUM(g.replacement_cents) AS replacement_cents"
        " FROM careedu_garments g JOIN careedu_people p ON p.id = g.person_id"
        " WHERE p.institution_id = ? GROUP BY g.status ORDER BY g.status",
        (institution["id"],),
    )
    total = sum(int(r["garments"]) for r in rows)
    in_laundry = next((r for r in rows if r["status"] == "in_laundry"), None)
    return {
        "institution_code": institution_code,
        "by_status": rows,
        "total_garments": total,
        "in_laundry": int(in_laundry["garments"]) if in_laundry else 0,
        "in_laundry_share_bps": ratio_bps(int(in_laundry["garments"]) if in_laundry else 0, total),
    }
