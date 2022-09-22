"""Budgets versus actuals by plant and cost centre.

A budget is a set of lines: cost centre x category amounts for a
period. Categories are the GL account kinds (revenue, expense) plus
the operational categories finance actually budgets -- the category
text is free but validated as a code, and actuals are matched to it
through the account kind of posted journal lines tagged with the
cost centre. Variance is reported in cents and basis points, with
favourable direction depending on whether the category is income or
spend. Approving a budget freezes its lines.
"""

from __future__ import annotations

from typing import Any

from linenloop import gl
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.validation import (
    check_listing,
    parse_period,
    require_choice,
    require_code,
    require_int,
    require_text,
)

BUDGET_STATUSES = ("draft", "approved", "archived")
# Categories whose variance is favourable when actual exceeds budget.
INCOME_CATEGORIES = ("revenue", "income", "sales")


@mutation
def create_budget(
    db: Database, actor: str, code: str, name: str, period_start: str, period_end: str
) -> Row:
    code = require_code(code)
    start, end = parse_period(period_start, period_end)
    ensure_new_code(db, "budgets", code, "budget")
    cursor = db.execute(
        "INSERT INTO budgets (code, name, period_start, period_end, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (code, require_text(name, "name"), start.isoformat(), end.isoformat(), utc_now()),
    )
    db.audit(actor, "budget.create", "budget", int(cursor.lastrowid or 0), {"code": code})
    return get_budget(db, code)


def get_budget(db: Database, code: str) -> Row:
    budget = fetch_by_code(db, "SELECT * FROM budgets WHERE code = ?", code, "budget")
    budget["lines"] = db.query(
        "SELECT bl.cost_centre_code, cc.name AS cost_centre_name,"
        " p.code AS plant_code, bl.category, bl.amount_cents"
        " FROM budget_lines bl JOIN cost_centres cc ON cc.code = bl.cost_centre_code"
        " LEFT JOIN plants p ON p.id = cc.plant_id WHERE bl.budget_id = ?"
        " ORDER BY bl.cost_centre_code, bl.category",
        (budget["id"],),
    )
    budget["total_cents"] = sum(int(line["amount_cents"]) for line in budget["lines"])
    return budget


def list_budgets(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    check_listing(limit)
    rows = db.query(
        "SELECT b.*, COALESCE(SUM(bl.amount_cents), 0) AS total_cents,"
        " COUNT(bl.id) AS line_count FROM budgets b"
        " LEFT JOIN budget_lines bl ON bl.budget_id = b.id"
        " GROUP BY b.id ORDER BY b.period_start, b.code LIMIT ?",
        (limit,),
    )
    if status is not None:
        require_choice(status, BUDGET_STATUSES, "budget status")
        rows = [row for row in rows if row["status"] == status]
    return rows


@mutation
def set_budget_line(
    db: Database,
    actor: str,
    budget_code: str,
    cost_centre_code: str,
    category: str,
    amount_cents: int,
) -> Row:
    budget = get_budget(db, budget_code)
    if budget["status"] != "draft":
        raise StateError(f"budget {budget_code} is {budget['status']}; lines are frozen")
    gl.get_cost_centre(db, cost_centre_code)
    category = require_code(category, "category")
    require_int(amount_cents, "budget amount", minimum=0)
    db.execute(
        "INSERT INTO budget_lines (budget_id, cost_centre_code, category, amount_cents)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(budget_id, cost_centre_code, category)"
        " DO UPDATE SET amount_cents = excluded.amount_cents",
        (budget["id"], cost_centre_code, category, amount_cents),
    )
    db.audit(
        actor,
        "budget.line",
        "budget",
        int(budget["id"]),
        {
            "code": budget_code,
            "centre": cost_centre_code,
            "category": category,
            "amount_cents": amount_cents,
        },
    )
    return get_budget(db, budget_code)


@mutation
def approve_budget(db: Database, actor: str, code: str) -> Row:
    budget = get_budget(db, code)
    if budget["status"] != "draft":
        raise StateError(f"budget {code} is {budget['status']}, not draft")
    if not budget["lines"]:
        raise StateError(f"budget {code} has no lines to approve")
    db.execute("UPDATE budgets SET status = 'approved' WHERE id = ?", (budget["id"],))
    db.audit(actor, "budget.approve", "budget", int(budget["id"]), {"code": code})
    return get_budget(db, code)


@mutation
def archive_budget(db: Database, actor: str, code: str) -> Row:
    budget = get_budget(db, code)
    if budget["status"] == "archived":
        raise StateError(f"budget {code} is already archived")
    db.execute("UPDATE budgets SET status = 'archived' WHERE id = ?", (budget["id"],))
    db.audit(actor, "budget.archive", "budget", int(budget["id"]), {"code": code})
    return get_budget(db, code)


def _actuals(db: Database, start: str, end: str) -> dict[tuple[str, str], int]:
    """Posted journal actuals keyed by (cost centre, account kind).

    Revenue actuals are credit-minus-debit; expense actuals are
    debit-minus-credit, so both read as positive amounts comparable
    with budget lines.
    """
    rows = db.query(
        "SELECT jl.cost_centre_code, a.kind,"
        " SUM(CASE WHEN a.kind = 'revenue'"
        "     THEN jl.credit_cents - jl.debit_cents"
        "     ELSE jl.debit_cents - jl.credit_cents END) AS actual_cents"
        " FROM journal_lines jl"
        " JOIN journal_entries je ON je.id = jl.entry_id"
        " JOIN gl_accounts a ON a.code = jl.account_code"
        " WHERE je.status IN ('posted', 'reversed')"
        " AND je.entry_date BETWEEN ? AND ?"
        " AND jl.cost_centre_code <> '' AND a.kind IN ('revenue', 'expense')"
        " GROUP BY jl.cost_centre_code, a.kind",
        (start, end),
    )
    return {(str(r["cost_centre_code"]), str(r["kind"])): int(r["actual_cents"]) for r in rows}


def budget_vs_actual(db: Database, code: str) -> dict[str, Any]:
    budget = get_budget(db, code)
    actuals = _actuals(db, str(budget["period_start"]), str(budget["period_end"]))
    lines: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for line in budget["lines"]:
        key = (str(line["cost_centre_code"]), str(line["category"]))
        seen.add(key)
        actual = actuals.get(key, 0)
        budgeted = int(line["amount_cents"])
        variance = actual - budgeted
        lines.append(
            {
                "cost_centre_code": key[0],
                "plant_code": line["plant_code"] or "",
                "category": key[1],
                "budget_cents": budgeted,
                "actual_cents": actual,
                "variance_cents": variance,
                "variance_bps": (variance * 10000 // budgeted) if budgeted else None,
                "favourable": variance >= 0 if key[1] in INCOME_CATEGORIES else variance <= 0,
            }
        )
    # Actuals with no budget line are reported too: unbudgeted spend
    # is exactly what a variance report must not hide.
    for (centre, category), actual in sorted(actuals.items()):
        if (centre, category) in seen or actual == 0:
            continue
        centre_row = gl.get_cost_centre(db, centre)
        lines.append(
            {
                "cost_centre_code": centre,
                "plant_code": centre_row["plant_code"] or "",
                "category": category,
                "budget_cents": 0,
                "actual_cents": actual,
                "variance_cents": actual,
                "variance_bps": None,
                "favourable": category in INCOME_CATEGORIES,
                "unbudgeted": True,
            }
        )
    totals = {
        "budget_cents": sum(int(line["budget_cents"]) for line in lines),
        "actual_cents": sum(int(line["actual_cents"]) for line in lines),
    }
    totals["variance_cents"] = totals["actual_cents"] - totals["budget_cents"]
    return {
        "code": code,
        "period_start": budget["period_start"],
        "period_end": budget["period_end"],
        "status": budget["status"],
        "lines": lines,
        "totals": totals,
    }


def budget_by_plant(db: Database, code: str) -> list[Row]:
    """Budget and actual rolled up to plant (unassigned centre = '')."""
    report = budget_vs_actual(db, code)
    by_plant: dict[str, dict[str, Any]] = {}
    for line in report["lines"]:
        plant = str(line["plant_code"])
        entry = by_plant.setdefault(
            plant, {"plant_code": plant, "budget_cents": 0, "actual_cents": 0}
        )
        entry["budget_cents"] += int(line["budget_cents"])
        entry["actual_cents"] += int(line["actual_cents"])
    rows = []
    for plant in sorted(by_plant):
        entry = by_plant[plant]
        entry["variance_cents"] = entry["actual_cents"] - entry["budget_cents"]
        rows.append(entry)
    return rows


@mutation
def copy_budget(
    db: Database, actor: str, source_code: str, new_code: str, period_start: str, period_end: str
) -> Row:
    source = get_budget(db, source_code)
    if not source["lines"]:
        raise ConflictError(f"budget {source_code} has no lines to copy")
    created = create_budget(db, actor, new_code, str(source["name"]), period_start, period_end)
    for line in source["lines"]:
        set_budget_line(
            db,
            actor,
            new_code,
            str(line["cost_centre_code"]),
            str(line["category"]),
            int(line["amount_cents"]),
        )
    db.audit(
        actor, "budget.copy", "budget", int(created["id"]), {"from": source_code, "to": new_code}
    )
    return get_budget(db, new_code)
