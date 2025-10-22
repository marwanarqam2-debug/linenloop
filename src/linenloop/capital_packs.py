"""Investor reporting pack: one period, reconciled to source.

A pack is built from lines -- revenue lines and receivable lines,
each naming its customer and invoice as coded strings -- and
finalising derives every headline number from those lines or from
the capital tables, never from a typed-in total: revenue and
receivables are line sums, the five ageing buckets partition the
receivables by days overdue at the as-of date and sum back to the
receivable total, per-customer concentration shares are
largest-remainder apportioned to sum to exactly 10000 basis
points, covenant pass/fail/waived counts read the tests whose
period ends inside the pack period, insured limits read live
cover at the as-of date, claims paid and factored gross read
their tables for the period. A finalised pack is frozen; a
correction is a new pack.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.capital_common import (
    allocate_exact,
    customer_code,
    insert_child_row,
    invoice_code,
    require_cents,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    sum_query,
)

PACK_STATUSES = ("draft", "finalised")
LINE_KINDS = ("revenue", "receivable")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"draft": ("finalised",), "finalised": ()}

_SELECT = "SELECT x.* FROM capital_packs x"
_AGEING = (
    "ageing_current_cents",
    "ageing_1_30_cents",
    "ageing_31_60_cents",
    "ageing_61_90_cents",
    "ageing_90_plus_cents",
)


@mutation
def create_pack(
    db: Database,
    actor: str,
    code: str,
    name: str,
    period_start: str,
    period_end: str,
    as_of: str,
) -> Row:
    code = v.require_code(code, "investor pack code")
    start, end = v.parse_period(period_start, period_end)
    asof = v.parse_date(as_of, "as of date")
    create_coded(
        db,
        actor,
        "capital_packs",
        "capital_pack",
        "investor pack",
        {
            "code": code,
            "name": v.require_text(name, "pack name"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "as_of": asof.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_pack(db, code)


def _pack_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "investor pack")


def get_pack(db: Database, code: str) -> Row:
    pack = _pack_row(db, code)
    pack["lines"] = list_child_rows(db, "capital_pack_lines", "pack_id", int(pack["id"]), 10000)
    pack["customers"] = db.query(
        "SELECT * FROM capital_pack_customers WHERE pack_id = ?"
        " ORDER BY share_bps DESC, customer_code",
        (pack["id"],),
    )
    return pack


def list_packs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, PACK_STATUSES)
    return list_select(db, _SELECT, "x.period_end, x.code", limit, ("x.status", cleaned))


@mutation
def add_pack_line(
    db: Database,
    actor: str,
    pack_code: str,
    line_kind: str,
    customer: str,
    invoice: str,
    amount_cents: int,
    due_on: str = "",
) -> Row:
    kind = v.require_choice(line_kind, LINE_KINDS, "line kind")
    customer = customer_code(customer)
    invoice = invoice_code(invoice)
    amount = require_cents(amount_cents, "line cents", 1)
    pack = _pack_row(db, pack_code)
    if pack["status"] != "draft":
        raise StateError(f"investor pack {pack_code} is {pack['status']}; lines need a draft pack")
    if kind == "receivable" and not due_on:
        raise StateError("a receivable line needs a due date for ageing")
    due = v.parse_date(due_on or str(pack["period_end"]), "due on").isoformat()
    existing = db.query_one(
        "SELECT id FROM capital_pack_lines WHERE pack_id = ? AND line_kind = ?"
        " AND invoice_code = ?",
        (pack["id"], kind, invoice),
    )
    if existing:
        raise StateError(f"invoice {invoice} already has a {kind} line in pack {pack_code}")
    insert_child_row(
        db,
        "capital_pack_lines",
        {
            "pack_id": int(pack["id"]),
            "line_kind": kind,
            "customer_code": customer,
            "invoice_code": invoice,
            "amount_cents": amount,
            "due_on": due,
        },
    )
    audit_row(
        db,
        actor,
        "capital_pack.line_add",
        "capital_pack",
        int(pack["id"]),
        {"code": pack_code, "line_kind": kind, "invoice_code": invoice, "amount_cents": amount},
    )
    return get_pack(db, pack_code)


def _bucket(days_overdue: int) -> int:
    if days_overdue <= 0:
        return 0
    if days_overdue <= 30:
        return 1
    if days_overdue <= 60:
        return 2
    if days_overdue <= 90:
        return 3
    return 4


@mutation
def finalise_pack(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "finalised on").isoformat()
    pack = _pack_row(db, code)
    if pack["status"] != "draft":
        raise StateError(f"investor pack {code} is {pack['status']}; finalising needs a draft")
    lines = list_child_rows(db, "capital_pack_lines", "pack_id", int(pack["id"]), 10000)
    if not lines:
        raise StateError(f"investor pack {code} has no lines; there is nothing to report")
    as_of = date.fromisoformat(str(pack["as_of"]))
    revenue = sum(int(line["amount_cents"]) for line in lines if line["line_kind"] == "revenue")
    receivables_lines = [line for line in lines if line["line_kind"] == "receivable"]
    receivables = sum(int(line["amount_cents"]) for line in receivables_lines)
    buckets = [0, 0, 0, 0, 0]
    by_customer: dict[str, int] = {}
    for line in receivables_lines:
        overdue = (as_of - date.fromisoformat(str(line["due_on"]))).days
        buckets[_bucket(overdue)] += int(line["amount_cents"])
        customer = str(line["customer_code"])
        by_customer[customer] = by_customer.get(customer, 0) + int(line["amount_cents"])
    shares = (
        allocate_exact(10000, sorted(by_customer.items()))
        if receivables
        else {customer: 0 for customer in by_customer}
    )
    for customer, amount in sorted(by_customer.items()):
        insert_child_row(
            db,
            "capital_pack_customers",
            {
                "pack_id": int(pack["id"]),
                "customer_code": customer,
                "receivable_cents": amount,
                "share_bps": shares[customer],
            },
        )
    top_customer, concentration = "", 0
    if by_customer:
        top_customer = min(by_customer, key=lambda c: (-by_customer[c], c))
        concentration = shares[top_customer]
    start, end = str(pack["period_start"]), str(pack["period_end"])
    counts = (
        db.query_one(
            "SELECT"
            " SUM(CASE WHEN result = 'pass' THEN 1 ELSE 0 END) AS passed,"
            " SUM(CASE WHEN result = 'fail' AND status = 'recorded' THEN 1 ELSE 0 END) AS failed,"
            " SUM(CASE WHEN status = 'waived' THEN 1 ELSE 0 END) AS waived"
            " FROM capital_covenant_tests WHERE period_end >= ? AND period_end <= ?",
            (start, end),
        )
        or {}
    )
    insured = sum_query(
        db,
        "SELECT COALESCE(SUM(l.limit_cents), 0) AS total FROM capital_insured_limits l"
        " JOIN capital_policies p ON p.id = l.policy_id"
        " WHERE l.status = 'active' AND p.status = 'active'"
        " AND l.approved_on <= ? AND l.expires_on >= ?"
        " AND p.starts_on <= ? AND p.ends_on >= ?",
        (pack["as_of"], pack["as_of"], pack["as_of"], pack["as_of"]),
    )
    claims_paid = sum_query(
        db,
        "SELECT COALESCE(SUM(paid_cents), 0) AS total FROM capital_claims"
        " WHERE paid_on >= ? AND paid_on <= ? AND status IN ('paid', 'closed')",
        (start, end),
    )
    factored = sum_query(
        db,
        "SELECT COALESCE(SUM(gross_cents), 0) AS total FROM capital_factor_batches"
        " WHERE status IN ('funded', 'settled') AND funded_on >= ? AND funded_on <= ?",
        (start, end),
    )
    values: dict[str, object] = {
        "revenue_cents": revenue,
        "receivables_cents": receivables,
        "top_customer_code": top_customer,
        "concentration_bps": concentration,
        "customer_count": len(by_customer),
        "covenant_pass": int(counts.get("passed") or 0),
        "covenant_fail": int(counts.get("failed") or 0),
        "covenant_waived": int(counts.get("waived") or 0),
        "insured_limit_cents": insured,
        "claims_paid_cents": claims_paid,
        "factored_gross_cents": factored,
    }
    values.update(dict(zip(_AGEING, buckets, strict=True)))
    assignments = ", ".join(f"{column} = ?" for column in values)
    db.execute(
        f"UPDATE capital_packs SET {assignments} WHERE id = ?",  # noqa: S608
        (*values.values(), pack["id"]),
    )
    move_status(
        db,
        actor,
        "capital_packs",
        "capital_pack",
        "investor pack",
        pack,
        "finalised",
        _TRANSITIONS,
        {"code": code, "revenue_cents": revenue, "receivables_cents": receivables},
        extra={"finalised_on": day},
    )
    return get_pack(db, code)
