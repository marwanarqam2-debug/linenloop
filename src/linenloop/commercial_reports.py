"""Commercial reports: exposure, tax liability, renewal pipeline.

These answer the questions a finance review actually asks. What is our
net exposure per customer once deposits held are counted against what
they owe? How much tax did we collect under each jurisdiction? Which
contract value renews (or lapses) in the next two quarters, and at what
proposed price movement? Each report states its basis so the numbers
can be tied back to invoices, deposits and contracts.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.billing import outstanding_cents
from linenloop.db import Database, Row


def net_exposure(db: Database) -> list[Row]:
    """Outstanding minus deposits held, against the credit limit."""
    customers = db.query(
        "SELECT id, code, credit_limit_cents FROM customers WHERE status != 'closed' ORDER BY code"
    )
    rows: list[Row] = []
    for customer in customers:
        outstanding = outstanding_cents(db, int(customer["id"]))
        held_row = db.query_one(
            "SELECT COALESCE(SUM(d.amount_cents), 0) - COALESCE(("
            " SELECT SUM(a.amount_cents) FROM deposit_applications a"
            " JOIN deposits dd ON dd.id = a.deposit_id WHERE dd.customer_id = d.customer_id"
            "), 0) AS held FROM deposits d WHERE d.customer_id = ?",
            (customer["id"],),
        )
        held = int(held_row["held"]) if held_row else 0
        limit = int(customer["credit_limit_cents"])
        net = outstanding - held
        rows.append(
            {
                "customer_code": customer["code"],
                "outstanding_cents": outstanding,
                "deposits_held_cents": held,
                "net_exposure_cents": net,
                "credit_limit_cents": limit,
                "headroom_cents": limit - net if limit else None,
                "over_limit": bool(limit and net > limit),
            }
        )
    return sorted(rows, key=lambda row: -int(row["net_exposure_cents"]))


def tax_liability(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Tax invoiced per jurisdiction, attributed through site assignment.

    Invoices carry no site; attribution follows the customer's site
    assignment in force on the invoice issue date, preferring the
    contract's site where the invoice period matches a contract. Where
    no assignment exists the tax lands in ``unassigned`` rather than
    vanishing -- that bucket is the data-quality alarm.
    """
    start, end = v.parse_period(period_start, period_end)
    invoices = db.query(
        "SELECT i.customer_id, i.issued_on, i.tax_cents, i.subtotal_cents FROM invoices i"
        " WHERE i.issued_on BETWEEN ? AND ? AND i.status != 'void'",
        (start.isoformat(), end.isoformat()),
    )
    buckets: dict[str, dict[str, int]] = {}
    for invoice in invoices:
        assignment = db.query_one(
            "SELECT j.code AS jurisdiction_code FROM customer_sites s"
            " JOIN site_tax_assignments a ON a.site_id = s.id"
            " JOIN tax_jurisdictions j ON j.id = a.jurisdiction_id"
            " WHERE s.customer_id = ? AND a.effective_from <= ?"
            " ORDER BY a.effective_from DESC LIMIT 1",
            (invoice["customer_id"], invoice["issued_on"]),
        )
        key = str(assignment["jurisdiction_code"]) if assignment else "unassigned"
        bucket = buckets.setdefault(key, {"invoices": 0, "subtotal_cents": 0, "tax_cents": 0})
        bucket["invoices"] += 1
        bucket["subtotal_cents"] += int(invoice["subtotal_cents"])
        bucket["tax_cents"] += int(invoice["tax_cents"])
    return [{"jurisdiction_code": key, **values} for key, values in sorted(buckets.items())]


def renewal_pipeline(db: Database, within_days: int = 180) -> list[Row]:
    """Contract value expiring soon, with renewal state and price move."""
    v.require_int(within_days, "within days", 0, 3650)
    horizon = (date.today() + timedelta(days=within_days)).isoformat()
    return db.query(
        "SELECT c.code AS contract_code, cu.code AS customer_code, c.ends_on,"
        " c.minimum_charge_cents,"
        " (SELECT COALESCE(SUM(cl.par_level * COALESCE(cl.rental_cents, i.rental_cents)), 0)"
        "  FROM contract_lines cl JOIN items i ON i.id = cl.item_id"
        "  WHERE cl.contract_id = c.id) AS weekly_par_value_cents,"
        " r.code AS renewal_code, r.status AS renewal_status,"
        " r.price_change_bps AS proposed_price_change_bps"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN contract_renewals r ON r.contract_id = c.id"
        "  AND r.status = 'proposed'"
        " WHERE c.ends_on IS NOT NULL AND c.ends_on <= ? AND c.status != 'ended'"
        " ORDER BY c.ends_on, c.code",
        (horizon,),
    )


def deposit_ageing(db: Database, as_of: str | None = None) -> list[Row]:
    """Held deposits by age bucket; old held money wants a decision."""
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    rows = db.query(
        "SELECT d.code, cu.code AS customer_code, d.received_on, d.amount_cents,"
        " d.amount_cents - COALESCE((SELECT SUM(amount_cents) FROM deposit_applications a"
        "  WHERE a.deposit_id = d.id), 0) AS held_cents"
        " FROM deposits d JOIN customers cu ON cu.id = d.customer_id"
        " ORDER BY d.received_on"
    )
    buckets: dict[str, dict[str, int]] = {}
    for row in rows:
        held = int(row["held_cents"])
        if held <= 0:
            continue
        age = (day - date.fromisoformat(str(row["received_on"]))).days
        label = (
            "0-90d"
            if age <= 90
            else "91-365d"
            if age <= 365
            else "1-2y"
            if age <= 730
            else "over 2y"
        )
        bucket = buckets.setdefault(label, {"deposits": 0, "held_cents": 0})
        bucket["deposits"] += 1
        bucket["held_cents"] += held
    order = ["0-90d", "91-365d", "1-2y", "over 2y"]
    return [{"age_bucket": label, **buckets[label]} for label in order if label in buckets]
