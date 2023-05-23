"""Demand-driven purchasing plans: forecast first, order second.

A plan snapshots, per consumable, the consumption history over a
stated window ending on a stated date, the cheapest active supplier
offer and its lead time, safety stock at a service level, stock on
hand and already on order -- then the packs needed to cover lead
time plus the plan horizon, with a need-by date (when stock reaches
safety level at mean demand) and an order-by date (need-by minus
lead time; in the past means expedite). Nothing orders by itself: a
second person approves the plan, and conversion drafts ordinary
purchase orders through the existing PO functions for the usual
approval chain. Lines with no supplier are planned and named, never
silently dropped, and stay unconverted until someone sources them.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import sourcing_common as common
from linenloop import sourcing_math as maths
from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.suppliers import cheapest_source

PLAN_STATUSES = ("draft", "approved", "converted", "cancelled")
LINE_STATUSES = ("proposed", "approved", "converted", "skipped")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("converted", "cancelled"),
    "converted": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT pp.*, p.code AS plant_code, COUNT(l.id) AS lines,"
    " COALESCE(SUM(l.estimated_cost_cents), 0) AS estimated_cost_cents,"
    " SUM(CASE WHEN l.status = 'converted' THEN 1 ELSE 0 END) AS converted_lines"
    " FROM purchase_plans pp LEFT JOIN plants p ON p.id = pp.plant_id"
    " LEFT JOIN purchase_plan_lines l ON l.plan_id = pp.id"
)
_LINE_SELECT = (
    "SELECT l.*, c.code AS consumable_code, c.name AS consumable_name, c.unit,"
    " s.code AS supplier_code, po.code AS purchase_order_code"
    " FROM purchase_plan_lines l"
    " JOIN consumables c ON c.id = l.consumable_id"
    " LEFT JOIN suppliers s ON s.id = l.supplier_id"
    " LEFT JOIN purchase_orders po ON po.id = l.purchase_order_id"
)


@mutation
def generate_plan(
    db: Database,
    actor: str,
    code: str,
    as_of: str,
    plant_code: str | None = None,
    horizon_days: int = 30,
    window_days: int = 90,
    service_level_percent: int = 95,
    category: str | None = None,
    notes: str = "",
) -> Row:
    """Build a draft plan from consumption history; zero-need lines omitted."""
    code = v.require_code(code, "plan code")
    on = v.parse_date(as_of, "as-of date")
    v.require_int(horizon_days, "horizon days", 1, 366)
    v.require_int(window_days, "window days", 1, 3650)
    maths.safety_stock(0.0, 0, service_level_percent)  # validates the service level
    if category is not None:
        from linenloop.consumables import CONSUMABLE_CATEGORIES

        category = v.require_choice(category, CONSUMABLE_CATEGORIES, "category")
    plant_id, _plant = common.plant_filter(db, plant_code)
    ensure_new_code(db, "purchase_plans", code, "purchase plan")
    cursor = db.execute(
        "INSERT INTO purchase_plans (code, plant_id, as_of, horizon_days, window_days,"
        " service_level_percent, created_by, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            on.isoformat(),
            horizon_days,
            window_days,
            service_level_percent,
            actor,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    plan_id = int(cursor.lastrowid or 0)
    usage = common.usage_by_consumable(db, on, window_days)
    on_hand = common.on_hand_by_consumable(db, plant_id)
    on_order = common.on_order_by_consumable(db, plant_id)
    offers = common.cheapest_offers(db)
    consumables = db.query(
        "SELECT * FROM consumables WHERE status = 'active'"
        " AND (? IS NULL OR category = ?) ORDER BY code",
        (category, category),
    )
    lines = 0
    for consumable in consumables:
        consumable_id = int(consumable["id"])
        mean, stddev, _total = usage.get(consumable_id, (0.0, 0.0, 0))
        offer = offers.get(consumable_id)
        lead = int(offer["lead_time_days"]) if offer else 0
        pack = int(offer["pack_quantity"]) if offer else 1
        minimum = int(offer["min_order_quantity"]) if offer else 1
        quantity = maths.plan_quantity(
            mean,
            stddev,
            lead,
            horizon_days,
            on_hand.get(consumable_id, 0),
            on_order.get(consumable_id, 0),
            pack,
            minimum,
            service_level_percent,
        )
        # A consumable below its stated reorder level with no usage
        # history still needs a line: history is one signal, the
        # operator's reorder level is another, and hiding either
        # would understate the plan.
        # A reorder level of zero means "not set", not "reorder at zero":
        # otherwise every untouched consumable would plan a line.
        below_reorder = int(consumable["reorder_level"]) > 0 and on_hand.get(
            consumable_id, 0
        ) <= int(consumable["reorder_level"])
        if quantity.need_quantity == 0 and not (below_reorder and mean == 0):
            continue
        need = quantity.need_quantity
        packs = quantity.packs
        reason = "covers lead time plus horizon at service level"
        if need == 0:
            need = max(int(consumable["reorder_level"]) - on_hand.get(consumable_id, 0), pack)
            packs = max(-(-need // pack), minimum)
            reason = "at or below reorder level with no usage history"
        if offer is None:
            packs = 0
            reason = "below target but no active supplier lists it"
        days = maths.days_until(mean, on_hand.get(consumable_id, 0), quantity.safety_stock)
        need_by = on + timedelta(days=days if days >= 0 else horizon_days)
        order_by = need_by - timedelta(days=lead)
        if order_by < on:
            reason += "; order-by date has passed, expedite"
        db.execute(
            "INSERT INTO purchase_plan_lines (plan_id, consumable_id, supplier_id, sku,"
            " on_hand, on_order, daily_mean_milli, daily_stddev_milli, lead_time_days,"
            " safety_stock, reorder_point, need_quantity, packs, pack_quantity,"
            " unit_price_cents, estimated_cost_cents, need_by_on, order_by_on, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                consumable_id,
                int(offer["supplier_id"]) if offer else None,
                str(offer["sku"]) if offer else "",
                on_hand.get(consumable_id, 0),
                on_order.get(consumable_id, 0),
                round(mean * 1000),
                round(stddev * 1000),
                lead,
                quantity.safety_stock,
                quantity.reorder_point,
                need,
                packs,
                pack,
                int(offer["unit_price_cents"]) if offer else 0,
                packs * (int(offer["unit_price_cents"]) if offer else 0),
                need_by.isoformat(),
                order_by.isoformat(),
                reason,
            ),
        )
        lines += 1
    db.audit(
        actor,
        "purchase_plan.generate",
        "purchase_plan",
        plan_id,
        {"code": code, "lines": lines},
    )
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE pp.code = ? GROUP BY pp.id",
        code,
        "purchase plan",
        "plan code",
    )


def list_plans(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, PLAN_STATUSES)
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR pp.status = ?) GROUP BY pp.id"
        " ORDER BY pp.as_of DESC, pp.code LIMIT ?",
        (status, status, limit),
    )


def plan_lines(db: Database, code: str, status: str | None = None) -> list[Row]:
    plan = get_plan(db, code)
    if status is not None:
        status = v.require_choice(status, LINE_STATUSES, "status")
    return db.query(
        f"{_LINE_SELECT} WHERE l.plan_id = ? AND (? IS NULL OR l.status = ?)"
        " ORDER BY l.order_by_on, c.code",
        (plan["id"], status, status),
    )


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


# Conversion, cancellation and overdue reporting live in
# purchase_plan_conversion; re-exported here so callers keep one
# import for the whole plan lifecycle.
from linenloop.purchase_plan_conversion import (  # noqa: E402
    cancel_plan,
    convert_plan,
    overdue_plan_lines,
)

__all__ = [
    "LINE_STATUSES",
    "PLAN_STATUSES",
    "add_plan_line",
    "adjust_plan_line",
    "approve_plan",
    "cancel_plan",
    "convert_plan",
    "generate_plan",
    "get_plan",
    "list_plans",
    "overdue_plan_lines",
    "plan_lines",
]
