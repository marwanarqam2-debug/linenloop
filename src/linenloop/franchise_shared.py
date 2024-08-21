"""Shared-service pools: central costs recharged to franchisees.

Central laundry, IT and insurance are bought once and recharged by an
allocation key stated on the pool: equal shares, declared units,
revenue base actually reported in the period, or plants/territories
operated in the period. Weights are derived from records, never
typed where a record exists; a participant whose derived weight is
zero refuses the allocation by name rather than silently receiving a
zero recharge. Shares use cumulative rounding and sum to the pool
total to the cent. Issuing makes allocations payable (payments live
in :mod:`linenloop.franchise_payments`); voiding after any payment
is refused.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_agreements import get_agreement
from linenloop.franchise_common import allocate_cumulative, parse_on, require_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select

POOL_KINDS = ("central_laundry", "it", "insurance", "marketing_services", "other")
ALLOCATION_KEYS = ("equal", "declared_units", "revenue_base", "plant_count", "territory_count")
POOL_STATUSES = ("draft", "allocated", "issued", "paid", "void")
_SELECT = "SELECT * FROM shared_service_pools"
_ALLOC_SELECT = (
    "SELECT al.*, a.code AS agreement_code, f.code AS franchisee_code "
    "FROM shared_service_allocations al "
    "JOIN franchise_agreements a ON a.id = al.agreement_id "
    "JOIN franchisees f ON f.id = a.franchisee_id"
)


@mutation
def add_pool(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    period_start: str,
    period_end: str,
    total_cents: int,
    allocation_key: str,
) -> Row:
    code = v.require_code(code, "pool code")
    start, end = v.parse_period(period_start, period_end)
    total = require_cents(total_cents, "pool total", minimum=1)
    ensure_new_code(db, "shared_service_pools", code, "shared-service pool")
    cursor = db.execute(
        "INSERT INTO shared_service_pools (code, name, kind, period_start, period_end,"
        " total_cents, allocation_key, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(kind, POOL_KINDS, "pool kind"),
            start.isoformat(),
            end.isoformat(),
            total,
            v.require_choice(allocation_key, ALLOCATION_KEYS, "allocation key"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "shared_service_pool.add",
        "shared_service_pool",
        int(cursor.lastrowid or 0),
        {"code": code, "total_cents": total},
    )
    return get_pool(db, code)


def get_pool(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE code = ?", code, "shared-service pool", "pool code")
    row["allocations"] = list_allocations(db, code)
    row["allocated_cents"] = sum(
        int(a["amount_cents"]) for a in row["allocations"] if a["status"] != "void"
    )
    row["paid_cents"] = sum(int(a["paid_cents"]) for a in row["allocations"])
    return row


def list_pools(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    checked = v.check_listing(limit, status, POOL_STATUSES)
    return list_select(db, _SELECT, "period_start, code", limit, ("status", checked))


def list_allocations(db: Database, pool_code: str, limit: int = 500) -> list[Row]:
    pool = fetch_by_code(
        db, _SELECT + " WHERE code = ?", pool_code, "shared-service pool", "pool code"
    )
    rows = list_select(db, _ALLOC_SELECT, "al.code", limit, ("al.pool_id", pool["id"]))
    for row in rows:
        row["outstanding_cents"] = int(row["amount_cents"]) - int(row["paid_cents"])
    return rows


def _weight(db: Database, pool: Row, agreement: Row, declared: int | None) -> int:
    key = str(pool["allocation_key"])
    if key == "equal":
        if declared is not None:
            raise ValidationError("equal allocation takes no declared units")
        return 1
    if key == "declared_units":
        if declared is None:
            raise ValidationError(f"declared_units allocation needs units for {agreement['code']}")
        if isinstance(declared, bool) or not isinstance(declared, int) or declared <= 0:
            raise ValidationError(
                f"declared units for {agreement['code']} must be a positive integer: {declared!r}"
            )
        return declared
    if declared is not None:
        raise ValidationError(
            f"{key} allocation derives weights; declared units would double-count"
        )
    if key == "revenue_base":
        row = db.query_one(
            "SELECT COALESCE(SUM(base_cents), 0) AS total FROM royalty_statements "
            "WHERE agreement_id = ? AND status IN ('issued', 'paid') "
            "AND period_start >= ? AND period_end <= ?",
            (agreement["id"], pool["period_start"], pool["period_end"]),
        )
        weight = int(row["total"]) if row else 0
    else:
        table = (
            "franchise_plant_assignments" if key == "plant_count" else "franchise_territory_grants"
        )
        row = db.query_one(
            f"SELECT COUNT(*) AS n FROM {table} WHERE agreement_id = ? "  # noqa: S608
            "AND starts_on <= ? AND COALESCE(ended_on, ends_on) >= ?",
            (agreement["id"], pool["period_end"], pool["period_start"]),
        )
        weight = int(row["n"]) if row else 0
    if weight <= 0:
        raise ConflictError(
            f"agreement {agreement['code']} has zero {key} weight in "
            f"{pool['period_start']}..{pool['period_end']}; it cannot "
            "share this pool"
        )
    return weight


@mutation
def allocate_pool(
    db: Database, actor: str, code: str, participants: list[tuple[str, int | None]]
) -> Row:
    """(Re)allocate a draft/allocated pool over named participants.

    Participants are explicit: the pool never guesses who shares a
    central cost. Order is the caller's and is preserved in codes;
    cumulative rounding makes the shares sum exactly regardless.
    """
    pool = fetch_by_code(db, _SELECT + " WHERE code = ?", code, "shared-service pool", "pool code")
    if pool["status"] not in ("draft", "allocated"):
        raise StateError(f"pool {code} is {pool['status']}; only draft pools allocate")
    if not participants:
        raise ValidationError("allocation needs at least one participant")
    codes = [name for name, _ in participants]
    if len(set(codes)) != len(codes):
        raise ValidationError("allocation names an agreement twice")
    agreements, weights = [], []
    for agreement_code, declared in participants:
        agreement = get_agreement(db, agreement_code)
        if agreement["status"] not in ("active", "suspended"):
            raise StateError(
                f"agreement {agreement_code} is {agreement['status']}; "
                "pool participants must be live"
            )
        if str(agreement["starts_on"]) > str(pool["period_end"]) or str(agreement["ends_on"]) < str(
            pool["period_start"]
        ):
            raise ValidationError(
                f"agreement {agreement_code} term does not overlap the pool period"
            )
        agreements.append(agreement)
        weights.append(_weight(db, pool, agreement, declared))
    shares = allocate_cumulative(int(pool["total_cents"]), weights)
    db.execute("DELETE FROM shared_service_allocations WHERE pool_id = ?", (pool["id"],))
    for agreement, weight, share in zip(agreements, weights, shares, strict=True):
        db.execute(
            "INSERT INTO shared_service_allocations (code, pool_id, agreement_id,"
            " weight_units, amount_cents) VALUES (?, ?, ?, ?, ?)",
            (f"{code}-{agreement['code']}", pool["id"], agreement["id"], weight, share),
        )
    db.execute("UPDATE shared_service_pools SET status = 'allocated' WHERE id = ?", (pool["id"],))
    db.audit(
        actor,
        "shared_service_pool.allocate",
        "shared_service_pool",
        int(pool["id"]),
        {
            "code": code,
            "participants": codes,
            "total_cents": pool["total_cents"],
            "allocation_key": pool["allocation_key"],
        },
    )
    return get_pool(db, code)


@mutation
def issue_pool(db: Database, actor: str, code: str, issued_on: str, due_on: str) -> Row:
    issued, due = parse_on(issued_on, "issued date"), parse_on(due_on, "due date")
    if due <= issued:
        raise ValidationError("due date must be after the issued date")
    pool = get_pool(db, code)
    if pool["status"] != "allocated":
        raise StateError(f"pool {code} is {pool['status']}; allocate before issuing")
    if int(pool["allocated_cents"]) != int(pool["total_cents"]):
        raise ConflictError(
            f"pool {code} allocations sum to {pool['allocated_cents']}, "
            f"not its total {pool['total_cents']}"
        )
    db.execute(
        "UPDATE shared_service_pools SET status = 'issued', issued_on = ?, due_on = ? WHERE id = ?",
        (issued.isoformat(), due.isoformat(), pool["id"]),
    )
    db.execute(
        "UPDATE shared_service_allocations SET status = 'issued' WHERE pool_id = ?", (pool["id"],)
    )
    db.audit(
        actor,
        "shared_service_pool.issue",
        "shared_service_pool",
        int(pool["id"]),
        {"code": code, "due_on": due.isoformat()},
    )
    return get_pool(db, code)


@mutation
def void_pool(db: Database, actor: str, code: str, reason: str) -> Row:
    reason = v.require_text(reason, "void reason")
    pool = get_pool(db, code)
    if pool["status"] in ("paid", "void"):
        raise StateError(f"pool {code} is {pool['status']}; it cannot be voided")
    if int(pool["paid_cents"]) > 0:
        raise ConflictError(f"pool {code} has payments; it cannot be voided")
    db.execute(
        "UPDATE shared_service_allocations SET status = 'void' WHERE pool_id = ?", (pool["id"],)
    )
    db.execute(
        "UPDATE shared_service_pools SET status = 'void', void_reason = ? WHERE id = ?",
        (reason, pool["id"]),
    )
    db.audit(
        actor,
        "shared_service_pool.void",
        "shared_service_pool",
        int(pool["id"]),
        {"code": code, "reason": reason},
    )
    return get_pool(db, code)
