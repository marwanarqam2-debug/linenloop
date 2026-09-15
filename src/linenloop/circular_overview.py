"""Circular readiness digest: what the desk owner asks daily.

Counts the physical flow (lots waiting to seal, sort or close,
shipments planned, in transit or overdue against their due date),
the proof flow (output batches awaiting verification, claims
awaiting a second person), partner health (active partners,
capacity windows nearly full, certifications expiring inside the
window) and the money duty (EPR obligations open, accrued and
overdue with the outstanding fee). Diversion to date rides along
so readiness never reads green while everything goes to landfill.

``ready`` is false exactly when something is already late or
unprovable: an overdue shipment, an overdue EPR obligation, an
active partner whose certification has expired, or a capacity
window with no room left. Drafts and open work are merely
unfinished. Dates are explicit; the window is an input, not a
guess, and nothing reads the clock.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_partners import committed_grams
from linenloop.db import Database, Row

# A capacity window at or past this utilisation is a planning
# risk: the next average lot will not fit.
CAPACITY_RISK_BPS = 9000


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def _sum(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def circular_overview(db: Database, as_of: str, window_days: int = 30) -> Row:
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    horizon = (day + timedelta(days=window_days)).isoformat()
    today = day.isoformat()

    overdue_shipments = _count(
        db,
        "SELECT COUNT(*) AS n FROM circular_shipments WHERE status = 'dispatched' AND due_on < ?",
        (today,),
    )
    overdue_epr = _count(
        db,
        "SELECT COUNT(*) AS n FROM circular_epr_obligations"
        " WHERE status <> 'settled' AND period_end_on < ?",
        (today,),
    )
    expired_certifications = _count(
        db,
        "SELECT COUNT(*) AS n FROM circular_partners"
        " WHERE status = 'active' AND certified_until_on < ?",
        (today,),
    )
    expiring_certifications = _count(
        db,
        "SELECT COUNT(*) AS n FROM circular_partners"
        " WHERE status = 'active' AND certified_until_on BETWEEN ? AND ?",
        (today, horizon),
    )
    capacity_risks = 0
    full_windows = 0
    for partner in db.query(
        "SELECT * FROM circular_partners WHERE status = 'active'"
        " AND capacity_start_on <= ? AND capacity_end_on >= ?",
        (today, today),
    ):
        utilisation = ratio_bps(committed_grams(db, partner), int(partner["capacity_grams"]))
        if utilisation >= CAPACITY_RISK_BPS:
            capacity_risks += 1
        if utilisation >= 10000:
            full_windows += 1

    sorted_total = _sum(
        db,
        "SELECT COALESCE(SUM(outcome_grams), 0) AS total"
        " FROM circular_sorting_runs WHERE status = 'completed'",
    )
    landfill_total = _sum(
        db,
        "SELECT COALESCE(SUM(landfill_grams), 0) AS total"
        " FROM circular_sorting_runs WHERE status = 'completed'",
    )
    return {
        "as_of": today,
        "window_days": window_days,
        "active_partners": _count(
            db, "SELECT COUNT(*) AS n FROM circular_partners WHERE status = 'active'"
        ),
        "draft_partners": _count(
            db, "SELECT COUNT(*) AS n FROM circular_partners WHERE status = 'draft'"
        ),
        "capacity_risks": capacity_risks,
        "full_capacity_windows": full_windows,
        "expired_certifications": expired_certifications,
        "expiring_certifications": expiring_certifications,
        "lots_received": _count(
            db, "SELECT COUNT(*) AS n FROM circular_lots WHERE status = 'received'"
        ),
        "lots_sealed": _count(
            db, "SELECT COUNT(*) AS n FROM circular_lots WHERE status = 'sealed'"
        ),
        "lots_sorting": _count(
            db, "SELECT COUNT(*) AS n FROM circular_lots WHERE status = 'sorting'"
        ),
        "lots_sorted": _count(
            db, "SELECT COUNT(*) AS n FROM circular_lots WHERE status = 'sorted'"
        ),
        "lots_closed": _count(
            db, "SELECT COUNT(*) AS n FROM circular_lots WHERE status = 'closed'"
        ),
        "open_sorting_runs": _count(
            db, "SELECT COUNT(*) AS n FROM circular_sorting_runs WHERE status = 'open'"
        ),
        "shipments_planned": _count(
            db, "SELECT COUNT(*) AS n FROM circular_shipments WHERE status = 'planned'"
        ),
        "shipments_dispatched": _count(
            db,
            "SELECT COUNT(*) AS n FROM circular_shipments WHERE status = 'dispatched'",
        ),
        "overdue_shipments": overdue_shipments,
        "unverified_outputs": _count(
            db,
            "SELECT COUNT(*) AS n FROM circular_output_batches WHERE status = 'draft'",
        ),
        "verified_net_output_grams": _sum(
            db,
            "SELECT COALESCE(SUM(net_grams), 0) AS total"
            " FROM circular_output_batches WHERE status = 'verified'",
        ),
        "draft_claims": _count(
            db, "SELECT COUNT(*) AS n FROM circular_claims WHERE status = 'draft'"
        ),
        "published_claims": _count(
            db, "SELECT COUNT(*) AS n FROM circular_claims WHERE status = 'published'"
        ),
        "epr_open": _count(
            db,
            "SELECT COUNT(*) AS n FROM circular_epr_obligations WHERE status = 'open'",
        ),
        "epr_accrued": _count(
            db,
            "SELECT COUNT(*) AS n FROM circular_epr_obligations WHERE status = 'accrued'",
        ),
        "epr_overdue": overdue_epr,
        "epr_outstanding_cents": _sum(
            db,
            "SELECT COALESCE(SUM(fee_cents - paid_cents), 0) AS total"
            " FROM circular_epr_obligations WHERE status <> 'settled'",
        ),
        "sorted_grams": sorted_total,
        "landfill_grams": landfill_total,
        "diversion_bps": ratio_bps(sorted_total - landfill_total, sorted_total),
        "ready": (
            overdue_shipments == 0
            and overdue_epr == 0
            and expired_certifications == 0
            and full_windows == 0
        ),
    }
