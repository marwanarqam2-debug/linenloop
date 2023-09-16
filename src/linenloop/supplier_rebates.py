"""Supplier contracts and volume rebates: money back, tracked honestly.

A contract pins a supplier, a period and a spend basis -- matched
supplier invoices (net of tax) or accepted goods receipts at ordered
prices -- plus retroactive volume tiers: the highest threshold the
period spend reaches sets one flat rate on the whole spend. Accrual
recomputes from source documents every time, so an accrual is a
snapshot of evidence, not a number someone typed; recomputing after
more invoices land updates the same accrual row, unless a settled
claim already relied on it. Claims draw against an accrual and move
draft -> submitted -> settled/rejected, never exceeding what accrued.
"""

from __future__ import annotations

from linenloop import sourcing_math as maths
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.suppliers import require_active_supplier

CONTRACT_STATUSES = ("draft", "active", "terminated")
CONTRACT_BASES = ("invoices", "receipts")
_CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("terminated",),
    "terminated": (),
}
_SELECT = (
    "SELECT sc.*, s.code AS supplier_code, s.name AS supplier_name,"
    " COUNT(DISTINCT t.id) AS tiers,"
    " COALESCE((SELECT SUM(accrued_cents) FROM rebate_accruals a"
    "   WHERE a.contract_id = sc.id), 0) AS accrued_cents"
    " FROM supplier_contracts sc JOIN suppliers s ON s.id = sc.supplier_id"
    " LEFT JOIN rebate_tiers t ON t.contract_id = sc.id"
)


@mutation
def add_contract(
    db: Database,
    actor: str,
    code: str,
    supplier_code: str,
    title: str,
    starts_on: str,
    ends_on: str,
    basis: str = "invoices",
    notes: str = "",
) -> Row:
    code = v.require_code(code, "contract code")
    supplier = require_active_supplier(db, supplier_code)
    start, end = v.parse_period(starts_on, ends_on)
    ensure_new_code(db, "supplier_contracts", code, "supplier contract")
    cursor = db.execute(
        "INSERT INTO supplier_contracts (code, supplier_id, title, basis, starts_on,"
        " ends_on, created_by, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            supplier["id"],
            v.require_text(title, "title"),
            v.require_choice(basis, CONTRACT_BASES, "basis"),
            start.isoformat(),
            end.isoformat(),
            actor,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    contract_id = int(cursor.lastrowid or 0)
    db.audit(actor, "supplier_contract.add", "supplier_contract", contract_id, {"code": code})
    return get_contract(db, code)


def get_contract(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE sc.code = ? GROUP BY sc.id",
        code,
        "supplier contract",
        "contract code",
    )


def list_contracts(
    db: Database,
    status: str | None = None,
    supplier_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CONTRACT_STATUSES)
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR sc.status = ?) AND (? IS NULL OR s.code = ?)"
        " GROUP BY sc.id ORDER BY sc.ends_on, sc.code LIMIT ?",
        (status, status, supplier_code, supplier_code, limit),
    )


def contract_tiers(db: Database, code: str) -> list[Row]:
    contract = get_contract(db, code)
    return db.query(
        "SELECT * FROM rebate_tiers WHERE contract_id = ? ORDER BY threshold_cents",
        (contract["id"],),
    )


def _tiers(db: Database, contract_id: int) -> list[maths.RebateTier]:
    return [
        maths.RebateTier(int(row["threshold_cents"]), int(row["rate_bps"]))
        for row in db.query(
            "SELECT * FROM rebate_tiers WHERE contract_id = ? ORDER BY threshold_cents",
            (contract_id,),
        )
    ]


@mutation
def add_tier(db: Database, actor: str, code: str, threshold_cents: int, rate_bps: int) -> Row:
    """Add a volume tier; the resulting ladder must not pay less for more."""
    contract = get_contract(db, code)
    if contract["status"] == "terminated":
        raise StateError(f"contract {code} is terminated; tiers are frozen")
    tiers = maths.validate_tiers(
        [*_tiers(db, int(contract["id"])), maths.RebateTier(threshold_cents, rate_bps)]
    )
    db.execute(
        "INSERT INTO rebate_tiers (contract_id, threshold_cents, rate_bps) VALUES (?, ?, ?)",
        (contract["id"], threshold_cents, rate_bps),
    )
    db.audit(
        actor,
        "supplier_contract.tier",
        "supplier_contract",
        int(contract["id"]),
        {
            "code": code,
            "threshold_cents": threshold_cents,
            "rate_bps": rate_bps,
            "tiers": len(tiers),
        },
    )
    return {**get_contract(db, code), "tiers_detail": contract_tiers(db, code)}


@mutation
def set_contract_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, CONTRACT_STATUSES, "status")
    contract = get_contract(db, code)
    check_transition(
        str(contract["status"]), status, _CONTRACT_TRANSITIONS, "supplier contract", code
    )
    if status == "active" and int(contract["tiers"]) == 0:
        raise ConflictError(f"contract {code} has no rebate tiers to activate")
    db.execute("UPDATE supplier_contracts SET status = ? WHERE id = ?", (status, contract["id"]))
    db.audit(
        actor,
        "supplier_contract.status",
        "supplier_contract",
        int(contract["id"]),
        {"code": code, "from": contract["status"], "to": status},
    )
    return get_contract(db, code)


def contract_spend(db: Database, code: str, period_start: str, period_end: str) -> Row:
    """Spend in a period on the contract's basis, from source documents."""
    contract = get_contract(db, code)
    start, end = v.parse_period(period_start, period_end)
    if start < v.parse_date(str(contract["starts_on"])) or end > v.parse_date(
        str(contract["ends_on"])
    ):
        raise ConflictError(
            f"period {start}..{end} lies outside contract {code}"
            f" ({contract['starts_on']}..{contract['ends_on']})"
        )
    if contract["basis"] == "invoices":
        row = db.query_one(
            "SELECT COALESCE(SUM(amount_cents - tax_cents), 0) AS spend_cents,"
            " COUNT(*) AS documents FROM supplier_invoices"
            " WHERE supplier_id = ? AND status IN ('matched', 'approved', 'paid')"
            " AND issued_on BETWEEN ? AND ?",
            (contract["supplier_id"], start.isoformat(), end.isoformat()),
        )
    else:
        row = db.query_one(
            "SELECT COALESCE(SUM(l.quantity_accepted * po.unit_price_cents), 0)"
            " AS spend_cents, COUNT(DISTINCT r.id) AS documents"
            " FROM goods_receipt_lines l"
            " JOIN goods_receipts r ON r.id = l.receipt_id"
            " JOIN purchase_order_lines po ON po.id = l.purchase_order_line_id"
            " JOIN purchase_orders o ON o.id = po.purchase_order_id"
            " WHERE o.supplier_id = ? AND r.received_on BETWEEN ? AND ?",
            (contract["supplier_id"], start.isoformat(), end.isoformat()),
        )
    spend = int(row["spend_cents"]) if row else 0
    rate, rebate = maths.rebate_for_spend(_tiers(db, int(contract["id"])), spend)
    gap = maths.next_tier_gap(_tiers(db, int(contract["id"])), spend)
    return {
        "contract_code": code,
        "basis": contract["basis"],
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "spend_cents": spend,
        "documents": int(row["documents"]) if row else 0,
        "rate_bps": rate,
        "rebate_cents": rebate,
        "next_tier_gap_cents": gap[0] if gap else None,
        "rebate_at_next_tier_cents": gap[1] if gap else None,
    }


@mutation
def accrue_rebate(db: Database, actor: str, code: str, period_start: str, period_end: str) -> Row:
    """Snapshot (or refresh) the accrual for one period of an active contract."""
    contract = get_contract(db, code)
    if contract["status"] != "active":
        raise StateError(f"contract {code} is {contract['status']}; only active contracts accrue")
    spend = contract_spend(db, code, period_start, period_end)
    existing = db.query_one(
        "SELECT * FROM rebate_accruals WHERE contract_id = ?"
        " AND period_start = ? AND period_end = ?",
        (contract["id"], spend["period_start"], spend["period_end"]),
    )
    if existing:
        settled = db.query_one(
            "SELECT COUNT(*) AS n FROM rebate_claims WHERE accrual_id = ? AND status = 'settled'",
            (existing["id"],),
        )
        if settled and int(settled["n"]) > 0:
            raise ConflictError(
                f"accrual for {code} {spend['period_start']}..{spend['period_end']}"
                " already has a settled claim; it cannot be recomputed"
            )
        db.execute(
            "UPDATE rebate_accruals SET spend_cents = ?, rate_bps = ?,"
            " accrued_cents = ?, computed_by = ? WHERE id = ?",
            (spend["spend_cents"], spend["rate_bps"], spend["rebate_cents"], actor, existing["id"]),
        )
        accrual_id = int(existing["id"])
    else:
        cursor = db.execute(
            "INSERT INTO rebate_accruals (contract_id, period_start, period_end,"
            " spend_cents, rate_bps, accrued_cents, computed_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                contract["id"],
                spend["period_start"],
                spend["period_end"],
                spend["spend_cents"],
                spend["rate_bps"],
                spend["rebate_cents"],
                actor,
                utc_now(),
            ),
        )
        accrual_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "rebate.accrue",
        "supplier_contract",
        int(contract["id"]),
        {"code": code, "accrued_cents": spend["rebate_cents"]},
    )
    row = db.query_one("SELECT * FROM rebate_accruals WHERE id = ?", (accrual_id,))
    return {
        **(row or {}),
        "contract_code": code,
        **{
            key: spend[key]
            for key in ("documents", "next_tier_gap_cents", "rebate_at_next_tier_cents")
        },
    }


def list_accruals(db: Database, code: str) -> list[Row]:
    contract = get_contract(db, code)
    return db.query(
        "SELECT a.*, COALESCE(SUM(CASE WHEN c.status IN ('draft', 'submitted', 'settled')"
        " THEN c.amount_cents END), 0) AS claimed_cents"
        " FROM rebate_accruals a LEFT JOIN rebate_claims c ON c.accrual_id = a.id"
        " WHERE a.contract_id = ? GROUP BY a.id ORDER BY a.period_start",
        (contract["id"],),
    )


def expiring_contracts(db: Database, as_of: str, within_days: int = 30) -> list[Row]:
    """Active contracts ending inside the window, already-expired included."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(f"{_SELECT} WHERE sc.status = 'active' GROUP BY sc.id ORDER BY sc.ends_on")
    return v.within_expiry_window(
        [{**row, "expires_on": row["ends_on"]} for row in rows], on, within_days
    )
