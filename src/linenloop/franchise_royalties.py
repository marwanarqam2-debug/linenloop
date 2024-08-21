"""Royalty statements, marketing fund and franchise payments.

A statement is one calendar month under one agreement. The franchisee
declares gross revenue and its tax/refund/discount components (all
explicit cents, with a source reference); the agreement's named
revenue base decides which components come off before the royalty and
marketing rates apply. Royalty due is the greater of the computed
rate amount and the monthly minimum prorated by covered days, so a
mid-month start pays a stated fraction of the minimum, never a
rounded-up whole month. Issuing posts the marketing contribution to
the fund ledger; voiding an issued statement reverses it, and only
while the fund can bear the reversal. Payments name exactly one
target (statement or shared-service allocation), never overpay, and
arrears are derived from due dates, not stored as a status.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, round_div
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_agreements import get_agreement
from linenloop.franchise_common import covered_days, month_period, parse_on, require_cents
from linenloop.franchise_fund import fund_balance_cents, record_fund_entry
from linenloop.records import ensure_new_code, fetch_by_code, list_select

STATEMENT_STATUSES = ("draft", "issued", "paid", "void")
FUND_KINDS = ("contribution", "spend", "adjustment")
_SELECT = (
    "SELECT s.*, a.code AS agreement_code, f.code AS franchisee_code "
    "FROM royalty_statements s JOIN franchise_agreements a ON a.id = s.agreement_id "
    "JOIN franchisees f ON f.id = a.franchisee_id"
)
_DEDUCTIONS = {
    "gross": (),
    "net_of_tax": ("tax_collected_cents",),
    "net_of_tax_refunds": ("tax_collected_cents", "refunds_cents"),
    "net_of_all": ("tax_collected_cents", "refunds_cents", "discounts_cents"),
}


def revenue_base_cents(kind: str, gross: int, tax: int, refunds: int, discounts: int) -> int:
    parts = {"tax_collected_cents": tax, "refunds_cents": refunds, "discounts_cents": discounts}
    return gross - sum(parts[field] for field in _DEDUCTIONS[kind])


@mutation
def add_statement(
    db: Database,
    actor: str,
    code: str,
    agreement_code: str,
    period_start: str,
    period_end: str,
    gross_cents: int,
    tax_collected_cents: int,
    refunds_cents: int,
    discounts_cents: int,
    source_ref: str,
) -> Row:
    """Compute a draft statement; every component is stated, none assumed."""
    code = v.require_code(code, "statement code")
    start, end, days_in_month = month_period(period_start, period_end)
    agreement = get_agreement(db, agreement_code)
    if agreement["status"] not in ("active", "suspended"):
        raise StateError(
            f"agreement {agreement_code} is {agreement['status']}; statements need a live agreement"
        )
    covered = covered_days(
        start,
        end,
        date.fromisoformat(str(agreement["starts_on"])),
        date.fromisoformat(str(agreement["ends_on"])),
    )
    if covered == 0:
        raise ValidationError(
            f"period {period_start}..{period_end} is outside the "
            f"agreement term {agreement['starts_on']}..{agreement['ends_on']}"
        )
    amounts = {
        field: require_cents(value, field.replace("_", " "), minimum=0)
        for field, value in (
            ("gross_cents", gross_cents),
            ("tax_collected_cents", tax_collected_cents),
            ("refunds_cents", refunds_cents),
            ("discounts_cents", discounts_cents),
        )
    }
    components = (
        amounts["tax_collected_cents"] + amounts["refunds_cents"] + amounts["discounts_cents"]
    )
    if components > amounts["gross_cents"]:
        raise ValidationError(
            f"tax+refunds+discounts {components} exceed gross {amounts['gross_cents']}"
        )
    duplicate = db.query_one(
        "SELECT code FROM royalty_statements WHERE agreement_id = ? AND period_start = ? "
        "AND status != 'void'",
        (agreement["id"], start.isoformat()),
    )
    if duplicate:
        raise ConflictError(
            f"agreement {agreement_code} already has statement "
            f"{duplicate['code']} for {period_start}"
        )
    base = revenue_base_cents(
        str(agreement["revenue_base"]),
        amounts["gross_cents"],
        amounts["tax_collected_cents"],
        amounts["refunds_cents"],
        amounts["discounts_cents"],
    )
    computed = bps_amount(base, int(agreement["royalty_bps"]))
    minimum = int(agreement["minimum_royalty_cents"])
    prorated = round_div(minimum * covered, days_in_month)
    royalty_due = max(computed, prorated)
    marketing_due = bps_amount(base, int(agreement["marketing_bps"]))
    ensure_new_code(db, "royalty_statements", code, "royalty statement")
    cursor = db.execute(
        "INSERT INTO royalty_statements (code, agreement_id, period_start, period_end,"
        " gross_cents, tax_collected_cents, refunds_cents, discounts_cents, base_cents,"
        " revenue_base, royalty_bps, computed_royalty_cents, minimum_cents,"
        " minimum_prorated_cents, covered_days, days_in_month, royalty_due_cents,"
        " marketing_bps, marketing_due_cents, total_due_cents, source_ref,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
        " ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            agreement["id"],
            start.isoformat(),
            end.isoformat(),
            amounts["gross_cents"],
            amounts["tax_collected_cents"],
            amounts["refunds_cents"],
            amounts["discounts_cents"],
            base,
            agreement["revenue_base"],
            agreement["royalty_bps"],
            computed,
            minimum,
            prorated,
            covered,
            days_in_month,
            royalty_due,
            agreement["marketing_bps"],
            marketing_due,
            royalty_due + marketing_due,
            v.require_text(source_ref, "source reference", 200),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "royalty_statement.add",
        "royalty_statement",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "agreement": agreement_code,
            "base_cents": base,
            "total_due_cents": royalty_due + marketing_due,
            "minimum_applied": prorated > computed,
        },
    )
    return get_statement(db, code)


def get_statement(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db, _SELECT + " WHERE s.code = ?", code, "royalty statement", "statement code"
    )
    row["outstanding_cents"] = int(row["total_due_cents"]) - int(row["paid_cents"])
    row["minimum_applied"] = int(row["minimum_prorated_cents"]) > int(row["computed_royalty_cents"])
    return row


def list_statements(
    db: Database, status: str | None = None, agreement_code: str | None = None, limit: int = 500
) -> list[Row]:
    checked = v.check_listing(limit, status, STATEMENT_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "s.period_start, s.code",
        limit,
        ("s.status", checked),
        ("a.code", agreement_code),
    )
    for row in rows:
        row["outstanding_cents"] = int(row["total_due_cents"]) - int(row["paid_cents"])
    return rows


@mutation
def issue_statement(db: Database, actor: str, code: str, issued_on: str, due_on: str) -> Row:
    """Issue a draft and post its marketing contribution to the fund."""
    issued, due = parse_on(issued_on, "issued date"), parse_on(due_on, "due date")
    if due <= issued:
        raise ValidationError("due date must be after the issued date")
    row = get_statement(db, code)
    if row["status"] != "draft":
        raise StateError(f"statement {code} is {row['status']}; only drafts issue")
    if issued < date.fromisoformat(str(row["period_end"])):
        raise ValidationError(
            f"issued date {issued_on} precedes the period end "
            f"{row['period_end']}; revenue is not known yet"
        )
    db.execute(
        "UPDATE royalty_statements SET status = 'issued', issued_on = ?, due_on = ? WHERE id = ?",
        (issued.isoformat(), due.isoformat(), row["id"]),
    )
    if int(row["marketing_due_cents"]) > 0:
        record_fund_entry(
            db,
            actor,
            f"{code}-MKT",
            "contribution",
            int(row["marketing_due_cents"]),
            int(row["id"]),
            issued.isoformat(),
            f"marketing contribution from statement {code}",
        )
    db.audit(
        actor,
        "royalty_statement.issue",
        "royalty_statement",
        int(row["id"]),
        {"code": code, "due_on": due.isoformat(), "total_due_cents": row["total_due_cents"]},
    )
    return get_statement(db, code)


@mutation
def void_statement(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    """Void an unpaid statement, reversing its fund contribution.

    Refused once any payment lands (money moved is corrected by a new
    statement, not by erasing this one) and refused if the fund has
    already spent the contribution.
    """
    day = parse_on(on, "void date")
    reason = v.require_text(reason, "void reason")
    row = get_statement(db, code)
    if int(row["paid_cents"]) > 0:
        raise ConflictError(f"statement {code} has payments; it cannot be voided")
    if row["status"] not in ("draft", "issued"):
        raise StateError(f"statement {code} is {row['status']}; it cannot be voided")
    if row["status"] == "issued" and int(row["marketing_due_cents"]) > 0:
        if fund_balance_cents(db) < int(row["marketing_due_cents"]):
            raise ConflictError(
                "marketing fund has spent this contribution; voiding would overdraw it"
            )
        record_fund_entry(
            db,
            actor,
            f"{code}-MKT-R",
            "adjustment",
            -int(row["marketing_due_cents"]),
            int(row["id"]),
            day.isoformat(),
            f"reversal of marketing contribution from voided statement {code}",
        )
    db.execute(
        "UPDATE royalty_statements SET status = 'void', void_reason = ? WHERE id = ?",
        (reason, row["id"]),
    )
    db.audit(
        actor,
        "royalty_statement.void",
        "royalty_statement",
        int(row["id"]),
        {"code": code, "reason": reason},
    )
    return get_statement(db, code)
