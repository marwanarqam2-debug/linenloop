"""Shared record plumbing: code lookup, uniqueness, status transitions.

Every coded entity repeats the same three shapes -- refuse a duplicate
code, fetch by code or raise a typed not-found, and validate a status
move against a transition table. They live here once, with table names
checked against a closed allowlist because identifiers cannot be bound
parameters. Entity-specific guards (open work, credit limits, stock
held) stay in the entity modules where they belong.
"""

from __future__ import annotations

from linenloop.db import Database, Row
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.validation import require_code

_CODED_TABLES = frozenset(
    {
        "customers",
        "items",
        "contracts",
        "deliveries",
        "wash_batches",
        "invoices",
        "charges",
        "rate_cards",
        "vehicles",
        "routes",
        "plants",
        "transfers",
        "repair_orders",
        "machines",
        "wash_schedules",
        "forecast_runs",
        "invoice_runs",
        "credit_notes",
        "customer_payments",
        "staff",
        "training_courses",
        "roster_shifts",
        "defect_codes",
        "inspections",
        "incidents",
        "corrective_actions",
        "suppliers",
        "consumables",
        "purchase_orders",
        "goods_receipts",
        "supplier_invoices",
        "supplier_payments",
        "cycle_counts",
    }
)


def ensure_new_code(db: Database, table: str, code: str, label: str) -> None:
    """Refuse ``code`` if a row in ``table`` already carries it."""
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    if db.query_one(f"SELECT id FROM {table} WHERE code = ?", (code,)):  # noqa: S608
        raise ConflictError(f"{label} code already exists: {code}")


def fetch_by_code(db: Database, sql: str, code: str, label: str, field: str = "code") -> Row:
    """Run a by-code query, raising the typed not-found when absent."""
    row = db.query_one(sql, (require_code(code, field),))
    if row is None:
        raise NotFoundError(f"no such {label}: {code}")
    return row


def check_transition(
    current: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    label: str,
    code: str,
) -> None:
    """Validate a status move, including the already-there case."""
    if target == current:
        raise StateError(f"{label} {code} is already {target}")
    if target not in transitions[current]:
        raise StateError(f"{label} {code} cannot move from {current} to {target}")
