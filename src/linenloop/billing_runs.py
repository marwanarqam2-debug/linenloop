"""Invoicing runs: batch generation with approval before issue.

Month-end billing is a batch, not forty separate commands. A run covers
a period; generating it drafts one invoice per customer with billable
activity (deliveries or pending charges), a second person approves the
run -- the creator cannot approve their own batch -- and issuing sends
every approved invoice through the ordinary credit-limit checks. Any
invoice that cannot issue is named; the rest still go out.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.billing import generate_invoice, get_invoice, issue_invoice
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import PartialError, StateError
from linenloop.records import ensure_new_code, fetch_by_code

RUN_STATUSES = ("draft", "generated", "approved", "issued", "cancelled")


def get_run(db: Database, code: str) -> Row:
    row = fetch_by_code(db, "SELECT * FROM invoice_runs WHERE code = ?", code, "invoice run")
    invoices = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(total_cents), 0) AS total"
        " FROM invoices WHERE run_id = ? GROUP BY status",
        (row["id"],),
    )
    row["invoice_count"] = sum(int(entry["n"]) for entry in invoices)
    row["total_cents"] = sum(int(entry["total"]) for entry in invoices)
    row["by_status"] = {str(entry["status"]): int(entry["n"]) for entry in invoices}
    return row


def list_runs(db: Database, limit: int = 100) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return [
        get_run(db, str(row["code"]))
        for row in db.query("SELECT code FROM invoice_runs ORDER BY code LIMIT ?", (limit,))
    ]


@mutation
def create_run(
    db: Database,
    actor: str,
    code: str,
    period_start: str,
    period_end: str,
    tax_rate_bps: int = 0,
) -> Row:
    code = v.require_code(code)
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    if end < start:
        raise StateError("period end must not be before period start")
    v.require_int(tax_rate_bps, "tax rate basis points", 0, 10000)
    ensure_new_code(db, "invoice_runs", code, "invoice run")
    cursor = db.execute(
        "INSERT INTO invoice_runs (code, period_start, period_end, tax_rate_bps,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, start.isoformat(), end.isoformat(), tax_rate_bps, actor, utc_now()),
    )
    db.audit(actor, "invoice_run.create", "invoice_run", int(cursor.lastrowid or 0), {})
    return get_run(db, code)


def run_candidates(db: Database, code: str) -> list[Row]:
    """Customers with billable activity in the run period (preview)."""
    run = get_run(db, code)
    return db.query(
        "SELECT cu.code AS customer_code,"
        " (SELECT COUNT(DISTINCT d.id) FROM deliveries d"
        "   JOIN contracts c ON c.id = d.contract_id"
        "   WHERE c.customer_id = cu.id AND d.scheduled_on BETWEEN ? AND ?"
        "   AND d.status IN ('delivered', 'picked_up', 'returned')) AS deliveries,"
        " (SELECT COUNT(*) FROM charges ch WHERE ch.customer_id = cu.id"
        "   AND ch.status = 'pending') AS pending_charges"
        " FROM customers cu WHERE cu.status != 'closed'"
        " ORDER BY cu.code",
        (run["period_start"], run["period_end"]),
    )


@mutation
def generate_run(db: Database, actor: str, code: str) -> dict[str, Any]:
    run = get_run(db, code)
    if run["status"] != "draft":
        raise StateError(f"run {code} is {run['status']}; generation needs a draft")
    created: list[str] = []
    skipped: list[str] = []
    for candidate in run_candidates(db, code):
        if not candidate["deliveries"] and not candidate["pending_charges"]:
            skipped.append(f"{candidate['customer_code']}: no billable activity")
            continue
        invoice_code = f"{code}-{candidate['customer_code']}"
        db.execute("SAVEPOINT run_invoice")
        try:
            invoice = generate_invoice(
                db,
                actor,
                invoice_code,
                str(candidate["customer_code"]),
                str(run["period_start"]),
                str(run["period_end"]),
                tax_rate_bps=int(run["tax_rate_bps"]),
            )
        except Exception as exc:  # one customer must not sink the batch
            db.execute("ROLLBACK TO run_invoice")
            skipped.append(f"{candidate['customer_code']}: {exc}")
        else:
            db.execute(
                "UPDATE invoices SET run_id = ? WHERE id = ?",
                (run["id"], invoice["id"]),
            )
            created.append(invoice_code)
        finally:
            db.execute("RELEASE run_invoice")
    if not created:
        raise StateError(f"run {code} generated no invoices: " + "; ".join(skipped))
    db.execute("UPDATE invoice_runs SET status = 'generated' WHERE id = ?", (run["id"],))
    db.audit(
        actor,
        "invoice_run.generate",
        "invoice_run",
        int(run["id"]),
        {"created": len(created), "skipped": len(skipped)},
    )
    return {"run": get_run(db, code), "created": created, "skipped": skipped}


@mutation
def approve_run(db: Database, actor: str, code: str) -> Row:
    run = get_run(db, code)
    if run["status"] != "generated":
        raise StateError(f"run {code} is {run['status']}; approval needs a generated run")
    if actor == run["created_by"]:
        raise StateError(f"run {code} was created by {actor}; a second person must approve it")
    db.execute(
        "UPDATE invoice_runs SET status = 'approved', approved_by = ?, approved_at = ?"
        " WHERE id = ?",
        (actor, utc_now(), run["id"]),
    )
    db.audit(actor, "invoice_run.approve", "invoice_run", int(run["id"]), {})
    return get_run(db, code)


@mutation
def issue_run(db: Database, actor: str, code: str, issued_on: str) -> dict[str, Any]:
    run = get_run(db, code)
    if run["status"] != "approved":
        raise StateError(f"run {code} is {run['status']}; issuing needs an approved run")
    v.parse_date(issued_on, "issue date")
    issued: list[str] = []
    failures: list[str] = []
    for invoice in db.query(
        "SELECT code FROM invoices WHERE run_id = ? AND status = 'draft' ORDER BY code",
        (run["id"],),
    ):
        db.execute("SAVEPOINT run_issue")
        try:
            issue_invoice(db, actor, str(invoice["code"]), issued_on)
        except Exception as exc:  # credit limits bite per customer, named here
            db.execute("ROLLBACK TO run_issue")
            failures.append(f"{invoice['code']}: {exc}")
        else:
            issued.append(str(invoice["code"]))
        finally:
            db.execute("RELEASE run_issue")
    if issued:
        db.execute("UPDATE invoice_runs SET status = 'issued' WHERE id = ?", (run["id"],))
    db.audit(
        actor,
        "invoice_run.issue",
        "invoice_run",
        int(run["id"]),
        {"issued": len(issued), "failures": len(failures)},
    )
    result = {"run": get_run(db, code), "issued": issued, "failures": failures}
    if failures:
        raise PartialError(
            f"run {code} issued {len(issued)} invoice(s); {len(failures)} failed: "
            + "; ".join(failures[:5])
        )
    return result


@mutation
def cancel_run(db: Database, actor: str, code: str) -> Row:
    run = get_run(db, code)
    if run["status"] not in ("draft", "generated"):
        raise StateError(f"run {code} is {run['status']} and cannot be cancelled")
    drafts = db.query(
        "SELECT code FROM invoices WHERE run_id = ? AND status = 'draft'", (run["id"],)
    )
    for invoice in drafts:
        from linenloop.billing import void_invoice

        void_invoice(db, actor, str(invoice["code"]))
    db.execute("UPDATE invoice_runs SET status = 'cancelled' WHERE id = ?", (run["id"],))
    db.audit(actor, "invoice_run.cancel", "invoice_run", int(run["id"]), {})
    return get_run(db, code)


def run_invoices(db: Database, code: str) -> list[Row]:
    run = get_run(db, code)
    codes = db.query("SELECT code FROM invoices WHERE run_id = ? ORDER BY code", (run["id"],))
    return [get_invoice(db, str(row["code"])) for row in codes]
