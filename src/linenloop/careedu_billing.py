"""Per-resident / per-student billing splits.

A charge names one person and one period; the split between person
and institution follows the person's stated billing mode at charge
time and both shares are stored, so a later mode change never
restates history. Shares sum to the amount exactly (person share
rounded half away from zero once, institution takes the remainder).
These are split records feeding the existing invoice surface, not a
second ledger: settling here marks the split settled, invoicing
stays with billing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import (
    date_range,
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
    ratio_bps,
    require_cents,
    set_coded_status,
    split_amount,
)
from linenloop.careedu_people import get_person, person_period_chargeable
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import list_select, sum_query

CHARGE_KINDS = ("laundry", "subscription", "overage", "replacement", "lost", "other")
CHARGE_STATUSES = ("open", "settled", "waived")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("settled", "waived"),
    "settled": (),
    "waived": (),
}
_SELECT = (
    "SELECT c.*, i.code AS institution_code, p.code AS person_code"
    " FROM careedu_charges c JOIN careedu_institutions i ON i.id = c.institution_id"
    " JOIN careedu_people p ON p.id = c.person_id"
)


@mutation
def add_charge(
    db: Database,
    actor: str,
    code: str,
    person_code: str,
    kind: str,
    amount_cents: int,
    period_start: str,
    period_end: str,
    reference: str,
) -> Row:
    """Charge one person for one period, split by their stated mode."""
    code = v.require_code(code)
    person = get_person(db, person_code)
    # Final charges after leaving are legitimate only for periods
    # inside the stay; the checks below enforce both bounds.
    amount = require_cents(amount_cents, "charge amount", minimum=1)
    starts, ends = date_range(period_start, period_end, "charge period")
    person_period_chargeable(person, starts.isoformat(), ends.isoformat())
    if person["left_on"] and starts > v.parse_date(str(person["left_on"]), "left date"):
        raise ConflictError(f"charge period starts after person {person_code} left")
    person_cents, institution_cents = split_amount(amount, int(person["split_bps"]))
    insert_coded(
        db,
        actor,
        "careedu_charges",
        "careedu_charge",
        code,
        {
            "institution_id": int(person["institution_id"]),
            "person_id": int(person["id"]),
            "kind": v.require_choice(kind, CHARGE_KINDS, "charge kind"),
            "amount_cents": amount,
            "person_cents": person_cents,
            "institution_cents": institution_cents,
            "split_bps": int(person["split_bps"]),
            "period_start": starts.isoformat(),
            "period_end": ends.isoformat(),
            "reference": v.optional_text(reference, "reference", 64),
        },
    )
    return get_charge(db, code)


def get_charge(db: Database, code: str) -> Row:
    return fetch_coded(db, "careedu_charges", code, "charge", _SELECT + " WHERE c.code = ?")


def list_charges(
    db: Database, person_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    person_id = int(fetch_person(db, person_code)["id"]) if person_code else None
    checked = v.check_listing(limit, status, CHARGE_STATUSES)
    return list_select(
        db,
        _SELECT,
        "c.period_start, c.code",
        limit,
        ("c.status", checked),
        ("c.person_id", person_id),
    )


@mutation
def set_charge_status(db: Database, actor: str, code: str, status: str, on: str) -> Row:
    day = v.parse_date(on, "status date")
    charge = get_charge(db, code)
    if day < v.parse_date(str(charge["period_start"]), "period start"):
        raise ConflictError("a charge cannot settle before its period starts")
    extra = {"settled_on": day.isoformat()} if status == "settled" else None
    set_coded_status(
        db,
        actor,
        "careedu_charges",
        "careedu_charge",
        code,
        status,
        CHARGE_STATUSES,
        _TRANSITIONS,
        extra=extra,
    )
    return get_charge(db, code)


def billing_split_report(
    db: Database, institution_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Who owes what at one institution for charges starting in a period.

    Open and settled charges count; waived charges are reported
    separately and excluded from the owed totals, so a waiver is
    visible rather than silently netted.
    """
    institution = fetch_institution(db, institution_code)
    starts, ends = date_range(period_start, period_end, "report period")
    rows = db.query(
        "SELECT p.code AS person_code, p.billing_mode,"
        " COUNT(*) AS charges, SUM(c.amount_cents) AS amount_cents,"
        " SUM(c.person_cents) AS person_cents,"
        " SUM(c.institution_cents) AS institution_cents"
        " FROM careedu_charges c JOIN careedu_people p ON p.id = c.person_id"
        " WHERE c.institution_id = ? AND c.status IN ('open', 'settled')"
        " AND c.period_start BETWEEN ? AND ?"
        " GROUP BY p.code, p.billing_mode ORDER BY p.code",
        (institution["id"], starts.isoformat(), ends.isoformat()),
    )
    waived = sum_query(
        db,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM careedu_charges"
        " WHERE institution_id = ? AND status = 'waived'"
        " AND period_start BETWEEN ? AND ?",
        (institution["id"], starts.isoformat(), ends.isoformat()),
    )
    total = sum(int(r["amount_cents"]) for r in rows)
    person_total = sum(int(r["person_cents"]) for r in rows)
    institution_total = sum(int(r["institution_cents"]) for r in rows)
    return {
        "institution_code": institution_code,
        "period_start": starts.isoformat(),
        "period_end": ends.isoformat(),
        "people": rows,
        "total_cents": total,
        "person_cents": person_total,
        "institution_cents": institution_total,
        "person_share_bps": ratio_bps(person_total, total),
        "waived_cents": waived,
        "reconciled": person_total + institution_total == total,
    }


def person_statement(db: Database, person_code: str) -> dict[str, object]:
    """One person's open balance by kind, exact cents."""
    person = fetch_person(db, person_code)
    rows = db.query(
        "SELECT kind, COUNT(*) AS charges, SUM(amount_cents) AS amount_cents,"
        " SUM(person_cents) AS person_cents FROM careedu_charges"
        " WHERE person_id = ? AND status = 'open' GROUP BY kind ORDER BY kind",
        (person["id"],),
    )
    return {
        "person_code": person_code,
        "billing_mode": str(person["billing_mode"]),
        "split_bps": int(person["split_bps"]),
        "open_by_kind": rows,
        "open_person_cents": sum(int(r["person_cents"]) for r in rows),
        "open_amount_cents": sum(int(r["amount_cents"]) for r in rows),
    }
