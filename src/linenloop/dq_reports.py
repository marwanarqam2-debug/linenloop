"""Data-quality outcomes: quarantine, scores and the built-in rules.

Running a rule lives in :mod:`linenloop.data_quality`; this module
owns what happens with the results -- the quarantine queue a human
works through, the per-table quality score from each rule's latest
run, and the seeded rule set covering the failures this schema can
actually suffer.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.data_quality import (
    QUARANTINE_STATUSES,
    create_rule,
    get_rule,
    validate_table,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError


def list_runs(db: Database, rule_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if rule_code is not None:
        get_rule(db, rule_code)
    rows = db.query(
        "SELECT r.*, ru.code AS rule_code, ru.table_name AS table_name"
        " FROM dq_runs r JOIN dq_rules ru ON ru.id = r.rule_id"
        " WHERE (? IS NULL OR ru.code = ?) ORDER BY r.id DESC LIMIT ?",
        (rule_code, rule_code, limit),
    )
    for row in rows:
        row["detail"] = json.loads(str(row["detail"]))
    return rows


def list_quarantine(
    db: Database,
    status: str | None = "open",
    table: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if table is not None:
        table = validate_table(table)
    status = v.check_listing(limit, status, QUARANTINE_STATUSES)
    return db.query(
        "SELECT q.*, r.code AS run_code, ru.code AS rule_code"
        " FROM dq_quarantine q"
        " JOIN dq_runs r ON r.id = q.run_id"
        " JOIN dq_rules ru ON ru.id = r.rule_id"
        " WHERE (? IS NULL OR q.status = ?) AND (? IS NULL OR q.table_name = ?)"
        " ORDER BY q.id LIMIT ?",
        (status, status, table, table, limit),
    )


@mutation
def decide_quarantine(db: Database, actor: str, quarantine_id: int, status: str) -> Row:
    """Accept or mark fixed an open quarantine entry.

    ``accepted`` means the row is known-bad and tolerated; ``fixed``
    asserts the domain data was corrected elsewhere. Neither edits
    the row, and a decided entry cannot be re-decided -- a fresh run
    re-quarantines it if it still violates.
    """
    status = v.require_choice(status, ("accepted", "fixed"), "quarantine decision")
    v.require_int(quarantine_id, "quarantine id", minimum=1)
    row = db.query_one("SELECT * FROM dq_quarantine WHERE id = ?", (quarantine_id,))
    if row is None:
        raise ValidationError(f"no such quarantine entry: {quarantine_id}")
    if row["status"] != "open":
        raise StateError(f"quarantine entry {quarantine_id} is already {row['status']}")
    db.execute(
        "UPDATE dq_quarantine SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?",
        (status, actor, utc_now(), quarantine_id),
    )
    db.audit(actor, "dq.quarantine_decide", "dq_quarantine", quarantine_id, {"status": status})
    decided = db.query_one("SELECT * FROM dq_quarantine WHERE id = ?", (quarantine_id,))
    if decided is None:  # pragma: no cover - row was just updated
        raise StateError(f"quarantine entry {quarantine_id} vanished")
    return decided


def quality_score(db: Database, table: str | None = None) -> list[Row]:
    """Per-table score in basis points from each rule's latest run.

    Only the latest run per active rule counts, so fixing data and
    re-running improves the score instead of averaging in history.
    A table with no checked rows scores ``None``: no evidence is not
    a perfect score.
    """
    if table is not None:
        table = validate_table(table)
    rows = db.query(
        "SELECT ru.table_name AS table_name, COUNT(*) AS rules,"
        " COALESCE(SUM(r.checked), 0) AS checked,"
        " COALESCE(SUM(r.violations), 0) AS violations"
        " FROM dq_rules ru"
        " JOIN dq_runs r ON r.id = (SELECT MAX(id) FROM dq_runs WHERE rule_id = ru.id)"
        " WHERE ru.status = 'active' AND (? IS NULL OR ru.table_name = ?)"
        " GROUP BY ru.table_name ORDER BY ru.table_name",
        (table, table),
    )
    result: list[Row] = []
    for row in rows:
        checked = int(row["checked"])
        violations = int(row["violations"])
        result.append(
            {
                "table": row["table_name"],
                "rules": int(row["rules"]),
                "checked": checked,
                "violations": violations,
                "score_bps": ((checked - violations) * 10000 // checked if checked else None),
            }
        )
    if table is not None and not result:
        result.append(
            {"table": table, "rules": 0, "checked": 0, "violations": 0, "score_bps": None}
        )
    return result


# Built-in rules for the core tables: the invariants the domain code
# promises, checked independently so a bug or a manual edit is caught
# by something other than the code that made it.
BUILTIN_RULES: tuple[tuple[str, str, str, str, str | None, dict[str, Any]], ...] = (
    ("DQ-CUST-CODE", "Customer codes present", "not_null", "customers", "code", {}),
    ("DQ-CUST-DUP", "Customer codes unique", "duplicate_code", "customers", None, {}),
    (
        "DQ-CUST-CREDIT",
        "Credit limits sane",
        "range",
        "customers",
        "credit_limit_cents",
        {"min": 0, "max": 100000000},
    ),
    ("DQ-ITEM-DUP", "Item codes unique", "duplicate_code", "items", None, {}),
    ("DQ-ITEM-RENTAL", "Rental prices non-negative", "range", "items", "rental_cents", {"min": 0}),
    (
        "DQ-ITEM-REPL",
        "Replacement prices non-negative",
        "range",
        "items",
        "replacement_cents",
        {"min": 0},
    ),
    (
        "DQ-CONTRACT-CUST",
        "Contracts reference customers",
        "orphan",
        "contracts",
        "customer_id",
        {"parent_table": "customers"},
    ),
    (
        "DQ-DELIVERY-CONTRACT",
        "Deliveries reference contracts",
        "orphan",
        "deliveries",
        "contract_id",
        {"parent_table": "contracts"},
    ),
    (
        "DQ-INVOICE-CUST",
        "Invoices reference customers",
        "orphan",
        "invoices",
        "customer_id",
        {"parent_table": "customers"},
    ),
    (
        "DQ-INVOICE-TOTAL",
        "Invoice totals non-negative",
        "range",
        "invoices",
        "total_cents",
        {"min": 0},
    ),
    (
        "DQ-CHARGE-AMOUNT",
        "Charge amounts non-negative",
        "range",
        "charges",
        "amount_cents",
        {"min": 0},
    ),
    (
        "DQ-STOCK-QTY",
        "Stock quantities non-negative",
        "range",
        "stock_balances",
        "quantity",
        {"min": 0},
    ),
    ("DQ-PIECE-TAG", "Piece tags unique", "unique", "pieces", "tag", {}),
    (
        "DQ-PIECE-ITEM",
        "Pieces reference items",
        "orphan",
        "pieces",
        "item_id",
        {"parent_table": "items"},
    ),
    (
        "DQ-PO-SUPPLIER",
        "Orders reference suppliers",
        "orphan",
        "purchase_orders",
        "supplier_id",
        {"parent_table": "suppliers"},
    ),
    (
        "DQ-CASE-CUST",
        "Cases reference customers",
        "orphan",
        "cases",
        "customer_id",
        {"parent_table": "customers"},
    ),
    ("DQ-AUDIT-ACTOR", "Audit rows name an actor", "not_null", "audit_log", "actor", {}),
)


@mutation
def seed_builtin_rules(db: Database, actor: str) -> Row:
    """Create any missing built-in rules; safe to run repeatedly."""
    created: list[str] = []
    existing: list[str] = []
    for code, name, kind, table, column, params in BUILTIN_RULES:
        if db.query_one("SELECT id FROM dq_rules WHERE code = ?", (code,)):
            existing.append(code)
            continue
        create_rule(db, actor, code, name, kind, table, column, dict(params))
        created.append(code)
    db.audit(
        actor,
        "dq.seed",
        "dq_rule",
        None,
        {"created": len(created), "existing": len(existing)},
    )
    return {"created": created, "existing": existing}
