"""Purchase plan line edits and second-person approval."""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.purchase_plans import _LINE_SELECT, _TRANSITIONS, get_plan
from linenloop.records import check_transition
from linenloop.suppliers import cheapest_source


def _line(db: Database, plan: Row, consumable_code: str) -> Row:
    consumable = get_consumable(db, consumable_code)
    row = db.query_one(
        f"{_LINE_SELECT} WHERE l.plan_id = ? AND l.consumable_id = ?",
        (plan["id"], consumable["id"]),
    )
    if row is None:
        raise ConflictError(f"plan {plan['code']} has no line for {consumable_code}")
    return row


@mutation
def adjust_plan_line(db: Database, actor: str, code: str, consumable_code: str, packs: int) -> Row:
    """Change a draft line's pack count; zero packs skips the line."""
    plan = get_plan(db, code)
    if plan["status"] != "draft":
        raise StateError(f"plan {code} is {plan['status']}; lines are frozen")
    line = _line(db, plan, consumable_code)
    v.require_int(packs, "packs", 0, 1000000)
    if packs and not line["supplier_id"]:
        raise ConflictError(f"{consumable_code} has no supplier; it cannot be ordered")
    db.execute(
        "UPDATE purchase_plan_lines SET packs = ?, estimated_cost_cents = ?,"
        " status = ? WHERE id = ?",
        (
            packs,
            packs * int(line["unit_price_cents"]),
            "proposed" if packs else "skipped",
            line["id"],
        ),
    )
    db.audit(
        actor,
        "purchase_plan.adjust",
        "purchase_plan",
        int(plan["id"]),
        {"consumable": consumable_code, "packs": packs},
    )
    return _line(db, plan, consumable_code)


@mutation
def add_plan_line(
    db: Database,
    actor: str,
    code: str,
    consumable_code: str,
    packs: int,
    need_by_on: str | None = None,
) -> Row:
    """Add a manual line to a draft plan at the cheapest active offer."""
    plan = get_plan(db, code)
    if plan["status"] != "draft":
        raise StateError(f"plan {code} is {plan['status']}; lines are frozen")
    consumable = get_consumable(db, consumable_code)
    v.require_int(packs, "packs", 1, 1000000)
    if db.query_one(
        "SELECT id FROM purchase_plan_lines WHERE plan_id = ? AND consumable_id = ?",
        (plan["id"], consumable["id"]),
    ):
        raise ConflictError(f"plan {code} already has a line for {consumable_code}")
    offers = cheapest_source(db, consumable_code)
    if not offers:
        raise ConflictError(f"no active supplier lists {consumable_code}")
    offer = offers[0]
    if packs < int(offer["min_order_quantity"]):
        raise ConflictError(
            f"sku {offer['sku']} has a minimum order of {offer['min_order_quantity']}"
        )
    need_by = (
        v.parse_date(need_by_on, "need-by date")
        if need_by_on
        else v.parse_date(str(plan["as_of"])) + timedelta(days=int(plan["horizon_days"]))
    )
    supplier = db.query_one(
        "SELECT lead_time_days FROM suppliers WHERE id = ?", (offer["supplier_id"],)
    )
    lead = int(supplier["lead_time_days"]) if supplier else 0
    db.execute(
        "INSERT INTO purchase_plan_lines (plan_id, consumable_id, supplier_id, sku,"
        " packs, pack_quantity, unit_price_cents, estimated_cost_cents,"
        " need_quantity, lead_time_days, need_by_on, order_by_on, reason)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'added manually')",
        (
            plan["id"],
            consumable["id"],
            offer["supplier_id"],
            offer["sku"],
            packs,
            offer["pack_quantity"],
            offer["unit_price_cents"],
            packs * int(offer["unit_price_cents"]),
            packs * int(offer["pack_quantity"]),
            lead,
            need_by.isoformat(),
            (need_by - timedelta(days=lead)).isoformat(),
        ),
    )
    db.audit(
        actor,
        "purchase_plan.line_add",
        "purchase_plan",
        int(plan["id"]),
        {"consumable": consumable_code, "packs": packs},
    )
    return _line(db, plan, consumable_code)


@mutation
def approve_plan(db: Database, actor: str, code: str) -> Row:
    """Approve a draft plan; the planner cannot approve their own plan."""
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), "approved", _TRANSITIONS, "purchase plan", code)
    proposed = db.query_one(
        "SELECT COUNT(*) AS n FROM purchase_plan_lines WHERE plan_id = ? AND status = 'proposed'",
        (plan["id"],),
    )
    if not proposed or int(proposed["n"]) == 0:
        raise ConflictError(f"plan {code} has no proposed lines to approve")
    if actor == plan["created_by"]:
        raise ConflictError(
            "the person who generated a purchase plan cannot approve it;"
            " approval needs a second person"
        )
    db.execute(
        "UPDATE purchase_plans SET status = 'approved', approved_by = ? WHERE id = ?",
        (actor, plan["id"]),
    )
    db.execute(
        "UPDATE purchase_plan_lines SET status = 'approved'"
        " WHERE plan_id = ? AND status = 'proposed'",
        (plan["id"],),
    )
    db.audit(actor, "purchase_plan.approve", "purchase_plan", int(plan["id"]), {"code": code})
    return get_plan(db, code)
