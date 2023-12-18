"""Healthcare reporting: the vertical on one page, exact cents.

Reports aggregate in SQL and state their as-of date. The summary
answers the morning questions -- protocols, open findings, usable
and expiring sterile packs, recalls, booked cases, open outbreaks
and quarantined value. Ward coverage names uncovered ward types."""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.healthcare_common import WARD_TYPES, count_rows, require_count
from linenloop.outbreak_stock import quarantine_summary
from linenloop.pack_maintenance import expiring_packs, pack_availability
from linenloop.ward_protocols import PROTOCOL_SELECT


def healthcare_summary(
    db: Database, as_of: str, customer_code: str | None = None
) -> dict[str, object]:
    """One-page healthcare position for a customer or the whole estate."""
    on = v.parse_date(as_of, "as-of date")
    customer_id = int(get_customer(db, customer_code)["id"]) if customer_code else None

    def scoped(sql: str) -> int:
        return count_rows(db, sql, (customer_id, customer_id))

    availability = pack_availability(db, on.isoformat())
    expiring = expiring_packs(db, on.isoformat(), 30)
    quarantine = quarantine_summary(db, customer_code)
    return {
        "as_of": on.isoformat(),
        "customer_code": customer_code or "-",
        "active_protocols": scoped(
            "SELECT COUNT(*) AS n FROM ward_protocols"
            " WHERE status = 'active' AND (? IS NULL OR customer_id = ?)"
        ),
        "enhanced_protocols_active": scoped(
            "SELECT COUNT(*) AS n FROM ward_protocols WHERE status = 'active'"
            " AND enhanced = 1 AND (? IS NULL OR customer_id = ?)"
        ),
        "open_findings": scoped(
            "SELECT COUNT(*) AS n FROM compliance_findings f"
            " JOIN compliance_checks c ON c.id = f.check_id"
            " JOIN ward_protocols p ON p.id = c.protocol_id"
            " WHERE f.status = 'open' AND (? IS NULL OR p.customer_id = ?)"
        ),
        "open_critical_findings": scoped(
            "SELECT COUNT(*) AS n FROM compliance_findings f"
            " JOIN compliance_checks c ON c.id = f.check_id"
            " JOIN ward_protocols p ON p.id = c.protocol_id"
            " WHERE f.status = 'open' AND f.severity = 'critical'"
            " AND (? IS NULL OR p.customer_id = ?)"
        ),
        "sterile_packs_available": sum(int(row["sterile_packs"]) for row in availability),
        "sterile_value_cents": sum(int(row["value_cents"]) for row in availability),
        "packs_expiring_30d": len(expiring),
        "recalled_packs": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM sterile_packs WHERE status = 'recalled'",
            (),
        ),
        "open_recalls": count_rows(
            db,
            "SELECT COUNT(*) AS n FROM pack_recalls WHERE status != 'closed'",
            (),
        ),
        "booked_cases": scoped(
            "SELECT COUNT(*) AS n FROM theatre_cases"
            " WHERE status IN ('scheduled', 'prepared', 'in_progress')"
            " AND (? IS NULL OR customer_id = ?)"
        ),
        "open_outbreaks": scoped(
            "SELECT COUNT(*) AS n FROM outbreaks"
            " WHERE status IN ('declared', 'contained')"
            " AND (? IS NULL OR customer_id = ?)"
        ),
        "quarantined_quantity": quarantine["quarantined_quantity"],
        "quarantined_value_cents": quarantine["quarantined_value_cents"],
    }


def ward_coverage(db: Database, customer_code: str) -> list[Row]:
    """Every ward type for a hospital: governed, enhanced, or uncovered."""
    customer = get_customer(db, customer_code)
    rows = db.query(
        "SELECT ward_type,"
        " SUM(CASE WHEN enhanced = 0 THEN 1 ELSE 0 END) AS standard_protocols,"
        " SUM(CASE WHEN enhanced = 1 THEN 1 ELSE 0 END) AS enhanced_protocols"
        " FROM ward_protocols WHERE customer_id = ? AND status = 'active'"
        " GROUP BY ward_type",
        (customer["id"],),
    )
    by_ward = {str(row["ward_type"]): row for row in rows}
    outbreaks = {
        str(row["ward_type"])
        for row in db.query(
            "SELECT DISTINCT ward_type FROM outbreaks WHERE customer_id = ?"
            " AND status IN ('declared', 'contained')",
            (customer["id"],),
        )
    }
    return [
        {
            "customer_code": customer_code,
            "ward_type": ward,
            "standard_protocols": int(by_ward[ward]["standard_protocols"])
            if ward in by_ward
            else 0,
            "enhanced_protocols": int(by_ward[ward]["enhanced_protocols"])
            if ward in by_ward
            else 0,
            "covered": ward in by_ward,
            "open_outbreak": ward in outbreaks,
        }
        for ward in WARD_TYPES
    ]


def pack_expiry_risk(db: Database, as_of: str, within_days: int) -> list[Row]:
    """Sterile packs expiring in the window, grouped by type and value."""
    on = v.parse_date(as_of, "as-of date")
    require_count(within_days, "within days", 0, 3650)
    return db.query(
        "SELECT t.code AS pack_type_code, COUNT(*) AS packs,"
        " SUM(t.price_cents) AS value_cents, MIN(p.expires_on) AS earliest_expiry"
        " FROM sterile_packs p JOIN sterile_pack_types t ON t.id = p.pack_type_id"
        " WHERE p.status = 'sterile' AND p.expires_on IS NOT NULL"
        " AND p.expires_on <= date(?, '+' || ? || ' days')"
        " GROUP BY t.id ORDER BY earliest_expiry, t.code",
        (on.isoformat(), within_days),
    )


def outbreak_costs(
    db: Database,
    period_start: str,
    period_end: str,
    customer_code: str | None = None,
) -> list[Row]:
    """Closed outbreaks in a period with their priced response."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT o.code AS outbreak_code, cu.code AS customer_code,"
        " o.ward_type, o.severity, o.declared_at, o.cleared_at,"
        " o.response_cost_cents,"
        " CAST(julianday(substr(o.cleared_at, 1, 10))"
        "   - julianday(substr(o.declared_at, 1, 10)) AS INTEGER)"
        "   AS days_to_clear"
        " FROM outbreaks o JOIN customers cu ON cu.id = o.customer_id"
        " WHERE o.status = 'closed'"
        " AND substr(o.closed_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR cu.code = ?)"
        " ORDER BY o.closed_at, o.code",
        (start.isoformat(), end.isoformat(), customer_code, customer_code),
    )


def protocols_due_audit(db: Database, as_of: str) -> list[Row]:
    """Active protocols whose compliance audit interval has elapsed."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(f"{PROTOCOL_SELECT} WHERE p.status = 'active' ORDER BY cu.code, p.code")
    due: list[Row] = []
    for row in rows:
        last = row["last_checked_at"]
        base = (
            date.fromisoformat(str(last)[:10])
            if last
            else date.fromisoformat(str(row["effective_from"]))
        )
        due_on = base + timedelta(days=int(row["audit_interval_days"]))
        if due_on <= on:
            due.append(
                {**row, "audit_due_on": due_on.isoformat(), "days_overdue": (on - due_on).days}
            )
    return due


def compliance_summary(
    db: Database,
    period_start: str,
    period_end: str,
    customer_code: str | None = None,
) -> Row:
    """Pass rate and open-finding shape for a period, in basis points."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS checks,"
        " COALESCE(SUM(CASE WHEN c.result = 'pass' THEN 1 ELSE 0 END), 0) AS passes,"
        " COALESCE(SUM(c.score_bps), 0) AS score_total,"
        " COALESCE(SUM(c.noncompliant_quantity), 0) AS noncompliant_quantity"
        " FROM compliance_checks c"
        " JOIN ward_protocols p ON p.id = c.protocol_id"
        " JOIN customers cu ON cu.id = p.customer_id"
        " WHERE substr(c.checked_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR cu.code = ?)",
        (start.isoformat(), end.isoformat(), customer_code, customer_code),
    )
    checks = int(row["checks"]) if row else 0
    passes = int(row["passes"]) if row else 0
    open_findings = count_rows(
        db,
        "SELECT COUNT(*) AS n FROM compliance_findings f"
        " JOIN compliance_checks c ON c.id = f.check_id"
        " JOIN ward_protocols p ON p.id = c.protocol_id"
        " JOIN customers cu ON cu.id = p.customer_id"
        " WHERE f.status = 'open' AND (? IS NULL OR cu.code = ?)",
        (customer_code, customer_code),
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "customer_code": customer_code or "-",
        "checks": checks,
        "passes": passes,
        "fails": checks - passes,
        "pass_rate_bps": (passes * 10000 // checks) if checks else None,
        "average_score_bps": (int(row["score_total"]) // checks if row and checks else None),
        "noncompliant_quantity": int(row["noncompliant_quantity"]) if row else 0,
        "open_findings": open_findings,
    }
