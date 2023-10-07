"""Rebate claims drawn against accruals, and the per-contract summary."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.supplier_rebates import get_contract
from linenloop.suppliers import get_supplier

CLAIM_STATUSES = ("draft", "submitted", "settled", "rejected")
_CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("submitted", "rejected"),
    "submitted": ("settled", "rejected"),
    "settled": (),
    "rejected": (),
}


@mutation
def add_claim(
    db: Database,
    actor: str,
    claim_code: str,
    contract_code: str,
    period_start: str,
    period_end: str,
    amount_cents: int,
    notes: str = "",
) -> Row:
    """Draft a claim against one period accrual, capped at the unclaimed rest."""
    claim_code = v.require_code(claim_code, "claim code")
    contract = get_contract(db, contract_code)
    start, end = v.parse_period(period_start, period_end)
    v.require_int(amount_cents, "claim amount", 1, 100000000)
    accrual = db.query_one(
        "SELECT * FROM rebate_accruals WHERE contract_id = ?"
        " AND period_start = ? AND period_end = ?",
        (contract["id"], start.isoformat(), end.isoformat()),
    )
    if accrual is None:
        raise ConflictError(
            f"contract {contract_code} has no accrual for {start}..{end}; accrue first"
        )
    claimed = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM rebate_claims"
        " WHERE accrual_id = ? AND status IN ('draft', 'submitted', 'settled')",
        (accrual["id"],),
    )
    unclaimed = int(accrual["accrued_cents"]) - int(claimed["total"] if claimed else 0)
    if amount_cents > unclaimed:
        raise ConflictError(f"claim {amount_cents}c exceeds the unclaimed accrual {unclaimed}c")
    ensure_new_code(db, "rebate_claims", claim_code, "rebate claim")
    cursor = db.execute(
        "INSERT INTO rebate_claims (code, contract_id, accrual_id, amount_cents,"
        " created_by, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            claim_code,
            contract["id"],
            accrual["id"],
            amount_cents,
            actor,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    claim_id = int(cursor.lastrowid or 0)
    db.audit(actor, "rebate.claim_add", "rebate_claim", claim_id, {"code": claim_code})
    return get_claim(db, claim_code)


def get_claim(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT c.*, sc.code AS contract_code, s.code AS supplier_code,"
        " a.period_start, a.period_end, a.accrued_cents"
        " FROM rebate_claims c JOIN supplier_contracts sc ON sc.id = c.contract_id"
        " JOIN suppliers s ON s.id = sc.supplier_id"
        " JOIN rebate_accruals a ON a.id = c.accrual_id WHERE c.code = ?",
        code,
        "rebate claim",
        "claim code",
    )


def list_claims(
    db: Database,
    status: str | None = None,
    contract_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CLAIM_STATUSES)
    return db.query(
        "SELECT c.*, sc.code AS contract_code, s.code AS supplier_code"
        " FROM rebate_claims c JOIN supplier_contracts sc ON sc.id = c.contract_id"
        " JOIN suppliers s ON s.id = sc.supplier_id"
        " WHERE (? IS NULL OR c.status = ?) AND (? IS NULL OR sc.code = ?)"
        " ORDER BY c.id DESC LIMIT ?",
        (status, status, contract_code, contract_code, limit),
    )


@mutation
def set_claim_status(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    settlement_ref: str = "",
) -> Row:
    """Submit, settle (with a reference) or reject a claim."""
    status = v.require_choice(status, CLAIM_STATUSES, "status")
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), status, _CLAIM_TRANSITIONS, "rebate claim", code)
    when = v.parse_date(on, "date").isoformat() if on else utc_now()[:10]
    if status == "settled" and not settlement_ref.strip():
        raise ConflictError("settling a rebate claim needs a settlement reference")
    db.execute(
        "UPDATE rebate_claims SET status = ?,"
        " submitted_on = CASE WHEN ? = 'submitted' THEN ? ELSE submitted_on END,"
        " settled_on = CASE WHEN ? = 'settled' THEN ? ELSE settled_on END,"
        " settlement_ref = CASE WHEN ? = 'settled' THEN ? ELSE settlement_ref END"
        " WHERE id = ?",
        (
            status,
            status,
            when,
            status,
            when,
            status,
            v.optional_text(settlement_ref, "settlement reference", 100),
            claim["id"],
        ),
    )
    db.audit(
        actor,
        "rebate.claim_status",
        "rebate_claim",
        int(claim["id"]),
        {"code": code, "from": claim["status"], "to": status},
    )
    return get_claim(db, code)


def rebate_summary(db: Database, supplier_code: str | None = None) -> list[Row]:
    """Accrued, claimed, settled and outstanding per contract."""
    if supplier_code:
        get_supplier(db, supplier_code)
    return db.query(
        "SELECT sc.code AS contract_code, s.code AS supplier_code, sc.status,"
        " sc.ends_on,"
        " COALESCE((SELECT SUM(accrued_cents) FROM rebate_accruals a"
        "   WHERE a.contract_id = sc.id), 0) AS accrued_cents,"
        " COALESCE((SELECT SUM(amount_cents) FROM rebate_claims c"
        "   WHERE c.contract_id = sc.id AND c.status IN ('draft', 'submitted')), 0)"
        "   AS open_claims_cents,"
        " COALESCE((SELECT SUM(amount_cents) FROM rebate_claims c"
        "   WHERE c.contract_id = sc.id AND c.status = 'settled'), 0) AS settled_cents"
        " FROM supplier_contracts sc JOIN suppliers s ON s.id = sc.supplier_id"
        " WHERE (? IS NULL OR s.code = ?) ORDER BY sc.code",
        (supplier_code, supplier_code),
    )
