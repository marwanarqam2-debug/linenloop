"""Dunning runs: applying a policy, previewing it, tracking items.

Split from :mod:`linenloop.dunning_policies` at the seam between
declaring a ladder and climbing it. The plan selection is shared by
preview and run, so what the preview promises is what the run does.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import promises as promise_module
from linenloop import validation as v
from linenloop.billing import list_invoices
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.dunning_policies import _step_for, get_policy
from linenloop.errors import NotFoundError, StateError
from linenloop.records import ensure_new_code, fetch_by_code, list_select

ITEM_STATUSES = ("pending", "sent", "acknowledged", "cancelled")
_ITEM_SELECT = (
    "SELECT di.*, inv.code AS invoice_code, cu.code AS customer_code,"
    " dr.code AS run_code FROM dunning_run_items di"
    " JOIN invoices inv ON inv.id = di.invoice_id"
    " JOIN customers cu ON cu.id = inv.customer_id"
    " JOIN dunning_runs dr ON dr.id = di.run_id"
)


def _plan(
    db: Database, policy: Row, day: date
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Which invoices a run would escalate, and which it would skip.

    Shared by the run and its preview so the preview cannot promise
    one thing and the run do another.
    """
    steps: list[Row] = policy["steps"]
    planned: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for invoice in list_invoices(db, status="overdue", limit=10000):
        if not invoice["due_on"] or int(invoice["balance_cents"]) <= 0:
            continue
        days = (day - v.parse_date(str(invoice["due_on"]), "due date")).days
        earned = _step_for(steps, days)
        if earned is None:
            skipped.append({"invoice_code": invoice["code"], "reason": "below_first_step"})
            continue
        if promise_module.active_promise_for(db, int(invoice["id"])) is not None:
            skipped.append({"invoice_code": invoice["code"], "reason": "active_promise"})
            continue
        last_item = db.query_one(
            "SELECT MAX(di.step_no) AS step, MAX(dr.as_of) AS as_of"
            " FROM dunning_run_items di JOIN dunning_runs dr ON dr.id = di.run_id"
            " WHERE di.invoice_id = ? AND dr.policy_id = ?",
            (invoice["id"], policy["id"]),
        )
        last_step = int(last_item["step"]) if last_item and last_item["step"] else 0
        legacy = db.query_one(
            "SELECT MAX(level) AS level FROM dunning_events WHERE invoice_id = ?",
            (invoice["id"],),
        )
        legacy_level = int(legacy["level"]) if legacy and legacy["level"] else 0
        target = int(earned["step_no"])
        last_on = str(last_item["as_of"]) if last_item and last_item["as_of"] else None
        if promise_module.broken_since(db, int(invoice["id"]), last_on):
            target = max(target, min(last_step + 1, len(steps)))
        if target <= last_step or target <= legacy_level:
            skipped.append({"invoice_code": invoice["code"], "reason": "already_escalated"})
            continue
        planned.append({"invoice": invoice, "step": steps[target - 1], "days_overdue": days})
    return planned, skipped


def _planned_row(entry: dict[str, Any], day: date) -> Row:
    invoice, step = entry["invoice"], entry["step"]
    return {
        "invoice_code": invoice["code"],
        "customer_code": invoice["customer_code"],
        "step_no": int(step["step_no"]),
        "action": step["action"],
        "days_overdue": entry["days_overdue"],
        "balance_cents": int(invoice["balance_cents"]),
        "fee_cents": int(step["fee_cents"]),
        "next_action_on": (day + timedelta(days=int(step["wait_days"]))).isoformat(),
    }


def preview_policy(db: Database, policy_code: str, as_of: str) -> dict[str, Any]:
    """What a run would do, without writing anything."""
    day = v.parse_date(as_of, "as-of date")
    policy = get_policy(db, policy_code)
    if policy["status"] != "active":
        raise StateError(f"dunning policy {policy_code} is retired")
    planned, skipped = _plan(db, policy, day)
    rows = [_planned_row(entry, day) for entry in planned]
    return {
        "policy_code": policy_code,
        "as_of": day.isoformat(),
        "would_create": rows,
        "would_skip": skipped,
        "balance_cents": sum(int(row["balance_cents"]) for row in rows),
        "fees_cents": sum(int(row["fee_cents"]) for row in rows),
    }


@mutation
def run_policy(db: Database, actor: str, code: str, policy_code: str, as_of: str) -> Row:
    """Apply a policy to every overdue invoice; record items and skips.

    An invoice advances when the step its age earns is past both its
    last policy item and its legacy dunning level. A promise broken
    since the last item forces at least one step of advance (capped
    at the final step): breaking a promise is itself an escalation
    event, even if the calendar has not reached the next threshold.
    """
    code = v.require_code(code)
    day = v.parse_date(as_of, "as-of date")
    policy = get_policy(db, policy_code)
    if policy["status"] != "active":
        raise StateError(f"dunning policy {policy_code} is retired")
    ensure_new_code(db, "dunning_runs", code, "dunning run")
    cursor = db.execute(
        "INSERT INTO dunning_runs (code, policy_id, as_of, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (code, policy["id"], day.isoformat(), actor, utc_now()),
    )
    run_id = int(cursor.lastrowid or 0)
    planned, skipped = _plan(db, policy, day)
    created: list[Row] = []
    for entry in planned:
        invoice = entry["invoice"]
        step = entry["step"]
        target = int(step["step_no"])
        next_action = day + timedelta(days=int(step["wait_days"]))
        item_cursor = db.execute(
            "INSERT INTO dunning_run_items (run_id, invoice_id, step_no, action,"
            " days_overdue, balance_cents, fee_cents, next_action_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                invoice["id"],
                target,
                step["action"],
                entry["days_overdue"],
                int(invoice["balance_cents"]),
                int(step["fee_cents"]),
                next_action.isoformat(),
            ),
        )
        db.execute(
            "INSERT INTO dunning_events (invoice_id, level, as_of, days_overdue,"
            " balance_cents, next_action_on, actor, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                invoice["id"],
                target,
                day.isoformat(),
                entry["days_overdue"],
                int(invoice["balance_cents"]),
                next_action.isoformat(),
                actor,
                utc_now(),
            ),
        )
        db.audit(
            actor,
            "dunning.item",
            "dunning_run_item",
            int(item_cursor.lastrowid or 0),
            {"invoice": invoice["code"], "step": target, "action": step["action"]},
        )
        created.append(_planned_row(entry, day))
    db.execute(
        "UPDATE dunning_runs SET items_created = ?, items_skipped = ? WHERE id = ?",
        (len(created), len(skipped), run_id),
    )
    db.audit(
        actor,
        "dunning.run",
        "dunning_run",
        run_id,
        {
            "code": code,
            "policy": policy_code,
            "created": len(created),
            "skipped": len(skipped),
        },
    )
    run = get_run(db, code)
    run["created"] = created
    run["skipped"] = skipped
    return run


def get_run(db: Database, code: str) -> Row:
    run = fetch_by_code(
        db,
        "SELECT dr.*, dp.code AS policy_code FROM dunning_runs dr"
        " JOIN dunning_policies dp ON dp.id = dr.policy_id WHERE dr.code = ?",
        code,
        "dunning run",
    )
    run["items"] = list_items(db, run_code=code, limit=10000)
    run["fees_cents"] = sum(int(item["fee_cents"]) for item in run["items"])
    return run


def list_items(
    db: Database,
    run_code: str | None = None,
    invoice_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    checked = v.check_listing(limit, status, ITEM_STATUSES)
    return list_select(
        db,
        _ITEM_SELECT,
        "di.id",
        limit,
        ("dr.code", run_code),
        ("inv.code", invoice_code),
        ("di.status", checked),
    )


@mutation
def set_item_status(db: Database, actor: str, item_id: int, status: str, on: str) -> Row:
    """Mark a dunning item sent, acknowledged or cancelled."""
    status = v.require_choice(status, ("sent", "acknowledged", "cancelled"), "item status")
    day = v.parse_date(on, "status date")
    v.require_int(item_id, "item id", minimum=1)
    row = db.query_one("SELECT * FROM dunning_run_items WHERE id = ?", (item_id,))
    if row is None:
        raise NotFoundError(f"no such dunning item: {item_id}")
    allowed = {"pending": ("sent", "cancelled"), "sent": ("acknowledged", "cancelled")}
    if status not in allowed.get(str(row["status"]), ()):
        raise StateError(f"dunning item {item_id} cannot move from {row['status']} to {status}")
    db.execute(
        "UPDATE dunning_run_items SET status = ?, sent_on = ? WHERE id = ?",
        (status, day.isoformat() if status == "sent" else row["sent_on"], item_id),
    )
    db.audit(actor, "dunning.item_status", "dunning_run_item", item_id, {"to": status})
    items = list_items(db, limit=10000)
    return next(item for item in items if int(item["id"]) == item_id)
