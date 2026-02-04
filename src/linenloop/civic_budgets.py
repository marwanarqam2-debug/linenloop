"""Budget-year spend tracking: allocations, commitments, actuals.

A budget year is one authority's money for one period. It may be
apportioned across categories by basis-point shares that sum to
exactly 10000; the allocated cents are largest-remainder split so
they sum to the budget to the cent. Spend then arrives as coded
entries -- a commitment reserves, an actual spends, a credit gives
back -- each dated inside the year and, once allocations exist,
charged to an allocated category. The caps are hard, the way
public money is: commitments may not pass the budget, actuals may
not pass the budget, and a credit may not take spend below zero.
Committed and spent on the year are recomputed from its entries,
never typed in; the forecast is the greater of the two, because
outstanding commitments are money already spoken for.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    allocate_exact,
    authority_code,
    insert_child_row,
    parse_pairs,
    ratio_bps,
    reference_code,
    require_bps,
    require_cents,
    stamp,
)
from linenloop.civic_frameworks import optional_framework_id
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    move_status,
    sum_query,
)

BUDGET_STATUSES = ("draft", "active", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("closed",),
    "closed": (),
}
ENTRY_KINDS = ("commitment", "actual", "credit")

_SELECT = "SELECT x.* FROM civic_budget_years x"


def _with_forecast(row: Row) -> Row:
    budget = int(row["budget_cents"])
    forecast = max(int(row["committed_cents"]), int(row["spent_cents"]))
    row["forecast_cents"] = forecast
    row["remaining_cents"] = budget - forecast
    row["utilisation_bps"] = ratio_bps(forecast, budget)
    return row


@mutation
def add_budget_year(
    db: Database,
    actor: str,
    code: str,
    authority: str,
    label: str,
    starts_on: str,
    ends_on: str,
    budget_cents: int,
) -> Row:
    code = v.require_code(code, "budget year code")
    authority = authority_code(authority)
    start, end = v.parse_period(starts_on, ends_on)
    overlap = db.query_one(
        "SELECT code FROM civic_budget_years WHERE authority_code = ?"
        " AND starts_on <= ? AND ends_on >= ?",
        (authority, end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"authority {authority} already has budget year {overlap['code']}"
            f" overlapping {start}..{end}; one budget per authority per period"
        )
    create_coded(
        db,
        actor,
        "civic_budget_years",
        "civic_budget_year",
        "budget year",
        {
            "code": code,
            "authority_code": authority,
            "label": v.require_text(label, "budget label"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "budget_cents": require_cents(budget_cents, "budget cents", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_budget_year(db, code)


def get_budget_year(db: Database, code: str) -> Row:
    return _with_forecast(fetch_coded_row(db, _SELECT, code, "budget year"))


@mutation
def set_budget_status(db: Database, actor: str, code: str, status: str) -> Row:
    budget = get_budget_year(db, code)
    move_status(
        db,
        actor,
        "civic_budget_years",
        "civic_budget_year",
        "budget year",
        budget,
        status,
        _TRANSITIONS,
    )
    return get_budget_year(db, code)


def allocations(db: Database, budget_id: int) -> list[Row]:
    return list_child_rows(db, "civic_budget_allocations", "budget_year_id", budget_id, 10000)


@mutation
def allocate_budget(db: Database, actor: str, code: str, allocation_spec: str) -> Row:
    """Apportion the budget across categories, exact to the cent.

    ``allocation_spec`` is ``category=share_bps,...`` with shares
    summing to exactly 10000; re-allocating replaces the previous
    apportionment while the year is draft or active.
    """
    pairs = parse_pairs(allocation_spec, "allocations")
    shares: list[tuple[str, int]] = []
    for category, share in pairs:
        cleaned = reference_code(category, "budget category")
        shares.append((cleaned, require_bps(share, f"share bps for {cleaned}")))
        if shares[-1][1] == 0:
            raise ValidationError(f"share bps for {cleaned} must be at least 1")
    total_share = sum(share for _, share in shares)
    if total_share != 10000:
        raise ValidationError(
            f"allocation shares sum to {total_share} bps, not 10000; apportion the whole budget"
        )
    budget = get_budget_year(db, code)
    if budget["status"] == "closed":
        raise StateError(f"budget year {code} is closed; its allocation is frozen")
    amounts = allocate_exact(int(budget["budget_cents"]), shares)
    db.execute("DELETE FROM civic_budget_allocations WHERE budget_year_id = ?", (budget["id"],))
    for category, share in shares:
        insert_child_row(
            db,
            "civic_budget_allocations",
            {
                "budget_year_id": int(budget["id"]),
                "category": category,
                "share_bps": share,
                "allocated_cents": amounts[category],
            },
        )
    audit_row(
        db,
        actor,
        "civic_budget_year.allocate",
        "civic_budget_year",
        int(budget["id"]),
        {"code": code, "categories": len(shares), "budget_cents": int(budget["budget_cents"])},
    )
    return budget_report(db, code)


def _recompute(db: Database, budget_id: int) -> None:
    committed = sum_query(
        db,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM civic_spend_entries"
        " WHERE budget_year_id = ? AND entry_kind = 'commitment'",
        (budget_id,),
    )
    actual = sum_query(
        db,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM civic_spend_entries"
        " WHERE budget_year_id = ? AND entry_kind = 'actual'",
        (budget_id,),
    )
    credit = sum_query(
        db,
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM civic_spend_entries"
        " WHERE budget_year_id = ? AND entry_kind = 'credit'",
        (budget_id,),
    )
    db.execute(
        "UPDATE civic_budget_years SET committed_cents = ?, spent_cents = ? WHERE id = ?",
        (committed, actual - credit, budget_id),
    )


@mutation
def add_spend_entry(
    db: Database,
    actor: str,
    code: str,
    budget_code: str,
    category: str,
    entry_kind: str,
    amount_cents: int,
    entry_on: str,
    reference: str,
    framework_code: str = "",
) -> Row:
    code = v.require_code(code, "spend entry code")
    category = reference_code(category, "budget category")
    kind = v.require_choice(entry_kind, ENTRY_KINDS, "entry kind")
    amount = require_cents(amount_cents, "spend amount cents", 1)
    day = v.parse_date(entry_on, "entry date")
    budget = get_budget_year(db, budget_code)
    if budget["status"] != "active":
        raise StateError(
            f"budget year {budget_code} is {budget['status']}; spend needs an active year"
        )
    if not str(budget["starts_on"]) <= day.isoformat() <= str(budget["ends_on"]):
        raise ValidationError(
            f"spend entry dated {day} sits outside budget year {budget_code}"
            f" {budget['starts_on']}..{budget['ends_on']}"
        )
    allocated = allocations(db, int(budget["id"]))
    if allocated and category not in {str(row["category"]) for row in allocated}:
        raise ValidationError(
            f"category {category} has no allocation in budget year {budget_code}; allocate it first"
        )
    total = int(budget["budget_cents"])
    if kind == "commitment" and int(budget["committed_cents"]) + amount > total:
        raise ConflictError(
            f"commitment would total {int(budget['committed_cents']) + amount} cents,"
            f" past the {total} cent budget of {budget_code}"
        )
    if kind == "actual" and int(budget["spent_cents"]) + amount > total:
        raise ConflictError(
            f"actual spend would total {int(budget['spent_cents']) + amount} cents,"
            f" past the {total} cent budget of {budget_code}"
        )
    if kind == "credit" and amount > int(budget["spent_cents"]):
        raise ConflictError(
            f"credit {amount} cents exceeds the {budget['spent_cents']} cents"
            f" spent in budget year {budget_code}"
        )
    create_coded(
        db,
        actor,
        "civic_spend_entries",
        "civic_spend_entry",
        "spend entry",
        {
            "code": code,
            "budget_year_id": int(budget["id"]),
            "framework_id": optional_framework_id(db, framework_code),
            "category": category,
            "entry_kind": kind,
            "amount_cents": amount,
            "entry_on": day.isoformat(),
            "reference_code": reference_code(reference, "reference code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    _recompute(db, int(budget["id"]))
    return budget_report(db, budget_code)


def budget_report(db: Database, code: str) -> Row:
    """The year with its allocations, category spend and entries."""
    budget = get_budget_year(db, code)
    rows = allocations(db, int(budget["id"]))
    for row in rows:
        spent = sum_query(
            db,
            "SELECT COALESCE(SUM(CASE entry_kind WHEN 'actual' THEN amount_cents"
            " WHEN 'credit' THEN -amount_cents ELSE 0 END), 0) AS total"
            " FROM civic_spend_entries WHERE budget_year_id = ? AND category = ?",
            (budget["id"], row["category"]),
        )
        row["spent_cents"] = spent
        row["remaining_cents"] = int(row["allocated_cents"]) - spent
        row["utilisation_bps"] = ratio_bps(spent, int(row["allocated_cents"]))
    budget["allocations"] = rows
    budget["allocated_cents"] = sum(int(row["allocated_cents"]) for row in rows)
    budget["unallocated_cents"] = int(budget["budget_cents"]) - int(budget["allocated_cents"])
    budget["entries"] = db.query(
        "SELECT e.*, f.code AS framework_code FROM civic_spend_entries e"
        " LEFT JOIN civic_frameworks f ON f.id = e.framework_id"
        " WHERE e.budget_year_id = ? ORDER BY e.entry_on, e.code LIMIT 10000",
        (budget["id"],),
    )
    return budget
