"""Self-service orders and par-based suggestions.

An order is placed by an active portal account with order access at
the site, against an active contract, under the ordering rule in
force at the placement moment. Placement is explicit -- the moment
is supplied, never read from the clock -- and checked against the
rule's weekdays and window; the delivery date must clear the lead
days (placement after the cut-off counts from the next day) and
fall on a contract delivery weekday. Lines name contracted items
only, inside the rule's per-line bounds and pack multiple, and are
valued at the contract rental price snapshot, so the order total
is exact integer cents and never moves when prices change later.

Par suggestions and stock counts live in
:mod:`linenloop.portal_suggest`; each order line snapshots the
par, latest count and suggested quantity it was placed against.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.portal_common import (
    audit,
    ceil_div,
    create_row,
    fetch_coded,
    insert_child_row,
    list_rows,
    parse_moment_text,
    require_access,
    require_active_account,
    require_pieces,
    require_role,
    resolve_contract,
    stamp,
)
from linenloop.portal_rules import line_bounds, resolve_rule
from linenloop.records import check_transition, record_status_change

ORDER_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "cancelled",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("pending_approval", "approved", "cancelled"),
    "pending_approval": ("approved", "rejected", "cancelled"),
    "approved": (),
    "rejected": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, a.code AS account_code, cu.code AS customer_code,"
    " s.code AS site_code, c.code AS contract_code, r.code AS rule_code"
    " FROM portal_orders x JOIN portal_accounts a ON a.id = x.account_id"
    " JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN customer_sites s ON s.id = x.site_id"
    " JOIN contracts c ON c.id = x.contract_id"
    " JOIN portal_order_rules r ON r.id = x.rule_id"
)


def contract_scope(db: Database, account: Row, contract_code: str) -> tuple[Row, int | None]:
    contract = resolve_contract(db, contract_code)
    if int(contract["customer_id"]) != int(account["customer_id"]):
        raise ConflictError(
            f"contract {contract_code} belongs to {contract['customer_code']},"
            f" not {account['customer_code']}"
        )
    if contract["status"] != "active":
        raise StateError(f"contract {contract_code} is {contract['status']}, not active")
    site_id = int(contract["site_id"]) if contract["site_id"] is not None else None
    return contract, site_id


def contract_lines(db: Database, contract_id: int) -> dict[str, Row]:
    rows = db.query(
        "SELECT i.id AS item_id, i.code AS item_code, cl.par_level,"
        " COALESCE(cl.rental_cents, i.rental_cents) AS rental_cents"
        " FROM contract_lines cl JOIN items i ON i.id = cl.item_id"
        " WHERE cl.contract_id = ? ORDER BY i.code",
        (contract_id,),
    )
    return {str(row["item_code"]): row for row in rows}


def latest_counts(db: Database, customer_id: int, site_id: int | None, on: date) -> dict[int, Row]:
    rows = db.query(
        "SELECT item_id, on_hand, counted_on, code FROM portal_stock_counts"
        " WHERE customer_id = ? AND site_id IS ? AND counted_on <= ?"
        " ORDER BY counted_on, id",
        (customer_id, site_id, on.isoformat()),
    )
    latest: dict[int, Row] = {}
    for row in rows:
        latest[int(row["item_id"])] = row
    return latest


def _check_placement(rule: Row, contract: Row, placed_at: str, delivery_on: str) -> date:
    placed_day, placed_time = parse_moment_text(placed_at)
    delivery = v.parse_date(delivery_on, "delivery date")
    weekdays = v.parse_weekdays(str(rule["order_weekdays"]))
    if placed_day.weekday() not in weekdays:
        raise ValidationError(
            f"{placed_day.isoformat()} is not an order day under rule {rule['code']}"
            f" ({rule['order_weekdays']})"
        )
    if not str(rule["window_start"]) <= placed_time < str(rule["window_end"]):
        raise ValidationError(
            f"placement at {placed_time} is outside the order window"
            f" {rule['window_start']}-{rule['window_end']} of rule {rule['code']}"
        )
    effective_day = placed_day + timedelta(days=1 if placed_time > str(rule["cutoff_time"]) else 0)
    earliest = effective_day + timedelta(days=int(rule["lead_days"]))
    if delivery < earliest:
        raise ValidationError(
            f"delivery {delivery.isoformat()} is before the earliest date"
            f" {earliest.isoformat()} allowed by rule {rule['code']}"
            f" (lead {rule['lead_days']} day(s), cut-off {rule['cutoff_time']})"
        )
    delivery_weekdays = v.parse_weekdays(str(contract["delivery_weekdays"]))
    if delivery.weekday() not in delivery_weekdays:
        raise ValidationError(
            f"{delivery.isoformat()} is not a delivery day for contract"
            f" {contract['code']} ({contract['delivery_weekdays']})"
        )
    return placed_day


@mutation
def create_order(
    db: Database,
    actor: str,
    code: str,
    account_code: str,
    contract_code: str,
    placed_at: str,
    delivery_on: str,
    lines: dict[str, int],
) -> dict[str, object]:
    """Create a draft self-service order with exact valued lines."""
    code = v.require_code(code, "portal order code")
    if not lines:
        raise ValidationError("an order needs at least one line")
    account = require_active_account(db, account_code)
    require_role(account, "orderer", "placing orders")
    contract, site_id = contract_scope(db, account, contract_code)
    require_access(db, account, site_id, "order", "placing orders")
    placed_day, _t = parse_moment_text(placed_at)
    rule = resolve_rule(db, int(account["customer_id"]), site_id, int(contract["id"]), placed_day)
    _check_placement(rule, contract, placed_at, delivery_on)
    contracted = contract_lines(db, int(contract["id"]))
    counts = latest_counts(db, int(account["customer_id"]), site_id, placed_day)
    prepared: list[dict[str, object]] = []
    total_pieces = 0
    total_cents = 0
    for item_code in sorted(lines):
        quantity = require_pieces(lines[item_code], f"quantity for {item_code}", 1)
        line = contracted.get(item_code)
        if line is None:
            raise ValidationError(f"item {item_code} is not on contract {contract_code}")
        low, high, pack, par_override = line_bounds(db, rule, int(line["item_id"]))
        if not low <= quantity <= high:
            raise ValidationError(
                f"quantity {quantity} for {item_code} is outside {low}-{high}"
                f" under rule {rule['code']}"
            )
        if quantity % pack:
            raise ValidationError(
                f"quantity {quantity} for {item_code} is not a multiple of pack {pack}"
            )
        par = par_override if par_override is not None else int(line["par_level"])
        count = counts.get(int(line["item_id"]))
        on_hand = int(count["on_hand"]) if count else None
        shortfall = max(0, par - (on_hand or 0))
        suggested = ceil_div(shortfall, pack) * pack if shortfall else 0
        amount = quantity * int(line["rental_cents"])
        total_pieces += quantity
        total_cents += amount
        prepared.append(
            {
                "item_id": int(line["item_id"]),
                "quantity": quantity,
                "unit_cents": int(line["rental_cents"]),
                "amount_cents": amount,
                "par_level": par,
                "on_hand": on_hand,
                "suggested_qty": suggested,
            }
        )
    if not int(rule["min_total_pieces"]) <= total_pieces <= int(rule["max_total_pieces"]):
        raise ValidationError(
            f"order total {total_pieces} pieces is outside"
            f" {rule['min_total_pieces']}-{rule['max_total_pieces']}"
            f" under rule {rule['code']}"
        )
    order_id = create_row(
        db,
        actor,
        "portal_orders",
        "portal_order",
        "portal order",
        {
            "code": code,
            "account_id": int(account["id"]),
            "customer_id": int(account["customer_id"]),
            "site_id": site_id,
            "contract_id": int(contract["id"]),
            "rule_id": int(rule["id"]),
            "placed_at": placed_at,
            "delivery_on": delivery_on,
            "status": "draft",
            "total_pieces": total_pieces,
            "total_cents": total_cents,
            "created_at": stamp(),
        },
        {"code": code, "account": account_code, "total_cents": total_cents},
    )
    for row in prepared:
        insert_child_row(db, "portal_order_lines", {"order_id": order_id, **row})
    return get_order(db, code)


def get_order(db: Database, code: str) -> dict[str, Any]:
    order = fetch_coded(db, _SELECT, code, "portal order")
    lines = db.query(
        "SELECT i.code AS item_code, l.quantity, l.unit_cents, l.amount_cents,"
        " l.par_level, l.on_hand, l.suggested_qty FROM portal_order_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.order_id = ? ORDER BY i.code",
        (order["id"],),
    )
    steps = db.query(
        "SELECT st.level, st.required_role, st.status, st.due_on,"
        " a.code AS decided_by, d.code AS delegated_from, st.decided_on,"
        " st.note, st.escalated_on FROM portal_approval_steps st"
        " LEFT JOIN portal_accounts a ON a.id = st.decided_by_account_id"
        " LEFT JOIN portal_accounts d ON d.id = st.delegated_from_account_id"
        " WHERE st.order_id = ? ORDER BY st.level",
        (order["id"],),
    )
    return {**order, "lines": lines, "approval_steps": steps}


def list_orders(
    db: Database,
    customer_code: str | None = None,
    account_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ORDER_STATUSES, "status")
    return list_rows(
        db,
        _SELECT,
        "x.code",
        limit,
        ("cu.code", customer_code),
        ("a.code", account_code),
        ("x.status", status),
    )


@mutation
def cancel_order(
    db: Database, actor: str, code: str, account_code: str, reason: str, on: str
) -> dict[str, object]:
    """Cancel a draft or pending order; requester or admin only."""
    order = fetch_coded(db, _SELECT, code, "portal order")
    account = require_active_account(db, account_code)
    if int(account["id"]) != int(order["account_id"]) and account["role"] != "admin":
        raise StateError(f"only the requester or an admin can cancel order {code}")
    if int(account["customer_id"]) != int(order["customer_id"]):
        raise ConflictError(f"portal account {account_code} is another customer's")
    check_transition(str(order["status"]), "cancelled", _TRANSITIONS, "portal order", code)
    db.execute(
        "UPDATE portal_approval_steps SET status = 'skipped'"
        " WHERE order_id = ? AND status IN ('pending', 'escalated')",
        (order["id"],),
    )
    record_status_change(db, actor, "portal_orders", "portal_order", code, order, "cancelled")
    db.execute(
        "UPDATE portal_orders SET cancel_reason = ?, decided_on = ? WHERE id = ?",
        (v.require_text(reason, "cancel reason"), v.parse_date(on, "on").isoformat(), order["id"]),
    )
    audit(db, actor, "portal_order.cancel", "portal_order", int(order["id"]), {"code": code})
    return get_order(db, code)
