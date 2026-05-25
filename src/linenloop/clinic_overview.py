"""Clinic readiness digest: what a service manager asks daily.

Counts active sites by kind, live programmes and units, sterile
stock by state, the exchange ledger's open ends (recorded but
unreconciled, disputed), quarantine pressure (open, overdue,
already breached), wearers past their uniform cycle, care visits
still scheduled in the past, and charge money drafted or approved
but not settled. ``ready`` is false exactly when something is
unsafe or unanswered -- an overdue decon case, an expired pack
still on the shelf, a disputed exchange, a visit nobody worked --
as opposed to drafts and unreconciled paperwork, which are merely
unfinished. The date is explicit; nothing reads the clock.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.clinic_common import parse_moment_text, ratio_bps
from linenloop.clinic_packs import expiring_packs
from linenloop.clinic_quarantine import decon_stats, overdue_quarantines
from linenloop.clinic_wearers import due_wearers
from linenloop.db import Database, Row
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def clinic_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date")
    day_text = day.isoformat()
    overdue = len(overdue_quarantines(db, f"{day_text}T23:59", 10000))
    expired_on_shelf = sum(
        1 for pack in expiring_packs(db, day_text, 0, 10000) if cast(int, pack["days_left"]) < 0
    )
    disputed = _count(db, "SELECT COUNT(*) AS n FROM clinic_exchanges WHERE status = 'disputed'")
    stale_visits = _count(
        db,
        "SELECT COUNT(*) AS n FROM clinic_visits WHERE status = 'scheduled' AND visit_on < ?",
        (day_text,),
    )
    stats = decon_stats(db)
    return {
        "as_of": day_text,
        "active_sites": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_sites WHERE status = 'active'"
        ),
        "dental_sites": _count(
            db,
            "SELECT COUNT(*) AS n FROM clinic_sites"
            " WHERE status = 'active' AND site_kind = 'dental'",
        ),
        "vet_sites": _count(
            db,
            "SELECT COUNT(*) AS n FROM clinic_sites WHERE status = 'active' AND site_kind = 'vet'",
        ),
        "ambulance_sites": _count(
            db,
            "SELECT COUNT(*) AS n FROM clinic_sites"
            " WHERE status = 'active' AND site_kind = 'ambulance'",
        ),
        "care_home_sites": _count(
            db,
            "SELECT COUNT(*) AS n FROM clinic_sites"
            " WHERE status = 'active' AND site_kind = 'care_home'",
        ),
        "active_programmes": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_programmes WHERE status = 'active'"
        ),
        "draft_programmes": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_programmes WHERE status = 'draft'"
        ),
        "active_units": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_units WHERE status = 'active'"
        ),
        "sterile_packs": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_packs WHERE status = 'sterile'"
        ),
        "issued_packs": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_packs WHERE status = 'issued'"
        ),
        "expired_packs_on_shelf": expired_on_shelf,
        "unreconciled_exchanges": _count(
            db, "SELECT COUNT(*) AS n FROM clinic_exchanges WHERE status = 'recorded'"
        ),
        "disputed_exchanges": disputed,
        "outstanding_pieces": sum_query(
            db,
            "SELECT COALESCE(SUM(delivered_qty - collected_qty), 0) AS total FROM clinic_exchanges",
            (),
        ),
        "open_quarantines": _count(
            db,
            "SELECT COUNT(*) AS n FROM clinic_quarantines WHERE status IN ('quarantined', 'decon')",
        ),
        "overdue_quarantines": overdue,
        "decon_breached_cases": int(stats["breached_cases"]),
        "due_wearers": len(due_wearers(db, day_text, None, 10000)),
        "stale_scheduled_visits": stale_visits,
        "unsettled_charge_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(total_cents), 0) AS total FROM clinic_charge_runs"
            " WHERE status IN ('draft', 'approved')",
            (),
        ),
        "ready": overdue == 0 and expired_on_shelf == 0 and disputed == 0 and stale_visits == 0,
    }


def programme_utilisation(
    db: Database, period_start: str, period_end: str, site_code: str | None = None
) -> list[Row]:
    """Per-programme exchange volume and flagged share for a period.

    The flagged share is exact basis points of collected pieces, so
    a programme whose returns keep arriving infectious is visible
    before its decon fees surprise anyone. Programmes with no
    exchanges in the period still appear, at zero: silence is a
    finding about utilisation, not a row to omit.
    """
    start, end = v.parse_period(period_start, period_end)
    site = v.require_code(site_code, "site code") if site_code else None
    rows = db.query(
        "SELECT s.code AS site_code, p.code AS programme_code, p.programme_kind,"
        " COUNT(e.id) AS exchange_count,"
        " COALESCE(SUM(e.delivered_qty), 0) AS delivered_qty,"
        " COALESCE(SUM(e.collected_qty), 0) AS collected_qty,"
        " COALESCE(SUM(e.flagged_qty), 0) AS flagged_qty"
        " FROM clinic_programmes p"
        " JOIN clinic_sites s ON s.id = p.site_id"
        " LEFT JOIN clinic_exchanges e ON e.programme_id = p.id"
        "   AND substr(e.occurred_at, 1, 10) BETWEEN ? AND ?"
        " WHERE p.status IN ('active', 'paused')"
        "   AND (? IS NULL OR s.code = ?)"
        " GROUP BY p.id ORDER BY s.code, p.code",
        (start.isoformat(), end.isoformat(), site, site),
    )
    for row in rows:
        row["flagged_bps"] = ratio_bps(int(row["flagged_qty"]), int(row["collected_qty"]))
    return rows


def exchange_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Exchange counts and piece totals by kind and status."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT exchange_kind, status, COUNT(*) AS exchange_count,"
        " SUM(delivered_qty) AS delivered_qty, SUM(collected_qty) AS collected_qty,"
        " SUM(flagged_qty) AS flagged_qty, SUM(variance_qty) AS variance_qty"
        " FROM clinic_exchanges"
        " WHERE substr(occurred_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY exchange_kind, status ORDER BY exchange_kind, status",
        (start.isoformat(), end.isoformat()),
    )


def pack_stock(db: Database, site_code: str | None = None) -> list[Row]:
    """Sterile-pack counts by site, pack kind and status."""
    site = v.require_code(site_code, "site code") if site_code else None
    return db.query(
        "SELECT s.code AS site_code, pk.pack_kind, pk.status, COUNT(*) AS pack_count,"
        " MIN(pk.expires_on) AS earliest_expiry"
        " FROM clinic_packs pk"
        " JOIN clinic_programmes p ON p.id = pk.programme_id"
        " JOIN clinic_sites s ON s.id = p.site_id"
        " WHERE (? IS NULL OR s.code = ?)"
        " GROUP BY s.code, pk.pack_kind, pk.status"
        " ORDER BY s.code, pk.pack_kind, pk.status",
        (site, site),
    )


def quarantine_ageing(db: Database, as_of: str) -> Row:
    """Open quarantine cases bucketed by hours past their deadline."""
    moment, _ = parse_moment_text(as_of, "as of moment")
    rows = db.query(
        "SELECT due_at, qty FROM clinic_quarantines"
        " WHERE status IN ('quarantined', 'decon') ORDER BY due_at"
    )
    buckets = {"within_sla": 0, "overdue_24h": 0, "overdue_72h": 0, "overdue_beyond": 0}
    pieces = dict.fromkeys(buckets, 0)
    for row in rows:
        due = v.parse_moment(str(row["due_at"]), "decon deadline")
        hours = int((moment - due).total_seconds()) // 3600
        if hours <= 0:
            bucket = "within_sla"
        elif hours <= 24:
            bucket = "overdue_24h"
        elif hours <= 72:
            bucket = "overdue_72h"
        else:
            bucket = "overdue_beyond"
        buckets[bucket] += 1
        pieces[bucket] += int(row["qty"])
    return {"as_of": v.moment_text(moment), "cases": buckets, "pieces": pieces}


def wearer_summary(db: Database, site_code: str | None = None) -> list[Row]:
    """Active uniform wearers and sets held, by site and role."""
    site = v.require_code(site_code, "site code") if site_code else None
    return db.query(
        "SELECT s.code AS site_code, w.role, COUNT(*) AS wearer_count,"
        " SUM(w.sets_issued) AS sets_issued"
        " FROM clinic_wearers w JOIN clinic_sites s ON s.id = w.site_id"
        " WHERE w.status = 'active' AND (? IS NULL OR s.code = ?)"
        " GROUP BY s.code, w.role ORDER BY s.code, w.role",
        (site, site),
    )
