"""Tax jurisdictions, effective-dated rates and site assignment.

A rate is never edited in place: a change is a new row effective from a
date, and the previous rate is closed the day before. Resolving the tax
for a site on a date therefore answers historically -- reissuing a
March invoice in June uses March's rate -- and an assignment change
(site moved between jurisdictions) is likewise effective-dated.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.money import tax_cents
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.sites import get_site


@mutation
def add_jurisdiction(db: Database, actor: str, code: str, name: str, country: str = "") -> Row:
    code = v.require_code(code, "jurisdiction code")
    ensure_new_code(db, "tax_jurisdictions", code, "jurisdiction code")
    cursor = db.execute(
        "INSERT INTO tax_jurisdictions (code, name, country, created_at) VALUES (?, ?, ?, ?)",
        (code, v.require_text(name, "name"), v.optional_text(country, "country", 80), utc_now()),
    )
    db.audit(actor, "tax.jurisdiction_add", "tax_jurisdiction", cursor.lastrowid, {"code": code})
    return get_jurisdiction(db, code)


def get_jurisdiction(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT * FROM tax_jurisdictions WHERE code = ?",
        code,
        "jurisdiction",
        "jurisdiction code",
    )


def list_jurisdictions(db: Database) -> list[Row]:
    return db.query(
        "SELECT j.*, (SELECT COUNT(*) FROM tax_rates r WHERE r.jurisdiction_id = j.id)"
        " AS rates, (SELECT COUNT(*) FROM site_tax_assignments a"
        " WHERE a.jurisdiction_id = j.id) AS assignments"
        " FROM tax_jurisdictions j ORDER BY j.code"
    )


@mutation
def set_rate(
    db: Database, actor: str, jurisdiction_code: str, rate_bps: int, effective_from: str
) -> Row:
    """Add a rate from a date, closing the rate it supersedes."""
    jurisdiction = get_jurisdiction(db, jurisdiction_code)
    v.require_int(rate_bps, "tax rate basis points", 0, 10000)
    start = v.parse_date(effective_from, "effective from")
    clash = db.query_one(
        "SELECT id FROM tax_rates WHERE jurisdiction_id = ? AND effective_from = ?",
        (jurisdiction["id"], start.isoformat()),
    )
    if clash:
        raise ConflictError(
            f"{jurisdiction_code} already has a rate effective {start.isoformat()};"
            " rates are corrected by a new effective date, never edited"
        )
    db.execute(
        "UPDATE tax_rates SET effective_to = ? WHERE jurisdiction_id = ?"
        " AND effective_from < ? AND (effective_to IS NULL OR effective_to >= ?)",
        (
            (start - timedelta(days=1)).isoformat(),
            jurisdiction["id"],
            start.isoformat(),
            start.isoformat(),
        ),
    )
    cursor = db.execute(
        "INSERT INTO tax_rates (jurisdiction_id, rate_bps, effective_from, created_at)"
        " VALUES (?, ?, ?, ?)",
        (jurisdiction["id"], rate_bps, start.isoformat(), utc_now()),
    )
    db.audit(
        actor,
        "tax.rate_set",
        "tax_rate",
        cursor.lastrowid,
        {"jurisdiction": jurisdiction_code, "rate_bps": rate_bps},
    )
    return {
        "jurisdiction_code": jurisdiction_code,
        "rate_bps": rate_bps,
        "effective_from": start.isoformat(),
    }


def list_rates(db: Database, jurisdiction_code: str) -> list[Row]:
    jurisdiction = get_jurisdiction(db, jurisdiction_code)
    return db.query(
        "SELECT rate_bps, effective_from, effective_to FROM tax_rates"
        " WHERE jurisdiction_id = ? ORDER BY effective_from",
        (jurisdiction["id"],),
    )


def rate_on(db: Database, jurisdiction_code: str, on: str) -> Row:
    jurisdiction = get_jurisdiction(db, jurisdiction_code)
    day = v.parse_date(on, "date").isoformat()
    row = db.query_one(
        "SELECT rate_bps, effective_from, effective_to FROM tax_rates"
        " WHERE jurisdiction_id = ? AND effective_from <= ?"
        " AND (effective_to IS NULL OR effective_to >= ?)"
        " ORDER BY effective_from DESC LIMIT 1",
        (jurisdiction["id"], day, day),
    )
    if row is None:
        raise NotFoundError(f"no {jurisdiction_code} tax rate in force on {day}")
    return {"jurisdiction_code": jurisdiction_code, "on": day, **row}


@mutation
def assign_site(
    db: Database,
    actor: str,
    customer_code: str,
    site_code: str,
    jurisdiction_code: str,
    effective_from: str,
) -> Row:
    site = get_site(db, customer_code, site_code)
    jurisdiction = get_jurisdiction(db, jurisdiction_code)
    start = v.parse_date(effective_from, "effective from")
    clash = db.query_one(
        "SELECT id FROM site_tax_assignments WHERE site_id = ? AND effective_from = ?",
        (site["id"], start.isoformat()),
    )
    if clash:
        raise ConflictError(
            f"site {customer_code}/{site_code} already assigned from {start.isoformat()}"
        )
    cursor = db.execute(
        "INSERT INTO site_tax_assignments (site_id, jurisdiction_id, effective_from, created_at)"
        " VALUES (?, ?, ?, ?)",
        (site["id"], jurisdiction["id"], start.isoformat(), utc_now()),
    )
    db.audit(
        actor,
        "tax.site_assign",
        "site_tax_assignment",
        cursor.lastrowid,
        {"site": site_code, "jurisdiction": jurisdiction_code},
    )
    return {
        "customer_code": customer_code,
        "site_code": site_code,
        "jurisdiction_code": jurisdiction_code,
        "effective_from": start.isoformat(),
    }


def site_rate_on(db: Database, customer_code: str, site_code: str, on: str) -> Row:
    """The jurisdiction and rate applying to a site on a date."""
    site = get_site(db, customer_code, site_code)
    day = v.parse_date(on, "date").isoformat()
    assignment = db.query_one(
        "SELECT j.code AS jurisdiction_code FROM site_tax_assignments a"
        " JOIN tax_jurisdictions j ON j.id = a.jurisdiction_id"
        " WHERE a.site_id = ? AND a.effective_from <= ?"
        " ORDER BY a.effective_from DESC LIMIT 1",
        (site["id"], day),
    )
    if assignment is None:
        raise NotFoundError(f"site {customer_code}/{site_code} has no tax jurisdiction on {day}")
    rate = rate_on(db, str(assignment["jurisdiction_code"]), day)
    return {"customer_code": customer_code, "site_code": site_code, **rate}


def contract_rate_on(db: Database, contract_code: str, on: str) -> Row | None:
    """Rate via the contract's site, or None when unassigned (caller decides)."""
    row = db.query_one(
        "SELECT cu.code AS customer_code, s.code AS site_code FROM contracts c"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id WHERE c.code = ?",
        (v.require_code(contract_code, "contract code"),),
    )
    if row is None or row["site_code"] is None:
        return None
    try:
        return site_rate_on(db, str(row["customer_code"]), str(row["site_code"]), on)
    except NotFoundError:
        return None


def tax_for_site(
    db: Database, customer_code: str, site_code: str, on: str, subtotal_cents: int
) -> Row:
    rate = site_rate_on(db, customer_code, site_code, on)
    return {
        **rate,
        "subtotal_cents": subtotal_cents,
        "tax_cents": tax_cents(subtotal_cents, int(rate["rate_bps"])),
    }


def resolve_customer_rate(db: Database, customer_code: str, on: str) -> Row | None:
    """Best tax rate for invoicing a customer on a date, or None.

    Prefers the site of an active contract, then any assigned site.
    Returning None (rather than guessing zero) lets the caller decide
    whether unassigned means untaxed or an error.
    """
    day = v.parse_date(on, "date").isoformat()
    row = db.query_one(
        "SELECT j.code AS jurisdiction_code, s.code AS site_code,"
        " CASE WHEN EXISTS (SELECT 1 FROM contracts c WHERE c.site_id = s.id"
        "                   AND c.status = 'active') THEN 0 ELSE 1 END AS rank"
        " FROM customer_sites s"
        " JOIN customers cu ON cu.id = s.customer_id"
        " JOIN site_tax_assignments a ON a.site_id = s.id"
        " JOIN tax_jurisdictions j ON j.id = a.jurisdiction_id"
        " WHERE cu.code = ? AND a.effective_from <= ?"
        " ORDER BY rank, a.effective_from DESC LIMIT 1",
        (v.require_code(customer_code, "customer code"), day),
    )
    if row is None:
        return None
    try:
        rate = rate_on(db, str(row["jurisdiction_code"]), day)
    except NotFoundError:
        return None
    return {"customer_code": customer_code, "site_code": row["site_code"], **rate}
