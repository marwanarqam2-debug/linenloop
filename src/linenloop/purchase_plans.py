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
from linenloop.purchase_orders import add_po_line, create_purchase_order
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


@mutation
def convert_plan(
    db: Database,
    actor: str,
    code: str,
    order_code_prefix: str,
    ordered_on: str | None = None,
) -> Row:
    """Draft one purchase order per supplier from approved plan lines.

    Lines without a supplier stay approved and are counted as skipped
    in the result; the plan only becomes ``converted`` when every
    approved line has an order. Draft orders still need the usual PO
    approval by a second person before they can be sent.
    """
    plan = get_plan(db, code)
    if plan["status"] != "approved":
        raise StateError(f"plan {code} is {plan['status']}; only approved plans convert")
    prefix = v.require_code(order_code_prefix, "order code prefix")
    lines = [row for row in plan_lines(db, code, "approved") if int(row["packs"]) > 0]
    orderable = [row for row in lines if row["supplier_id"]]
    if not orderable:
        raise ConflictError(f"plan {code} has no approved lines with a supplier to convert")
    by_supplier: dict[str, list[Row]] = {}
    for row in orderable:
        by_supplier.setdefault(str(row["supplier_code"]), []).append(row)
    drafted: list[Row] = []
    for index, supplier_code in enumerate(sorted(by_supplier), start=1):
        order_code = f"{prefix}-{index}"
        order = create_purchase_order(
            db,
            actor,
            order_code,
            supplier_code,
            plant_code=plan["plant_code"],
            ordered_on=ordered_on,
            notes=f"converted from purchase plan {code}",
        )
        for row in by_supplier[supplier_code]:
            add_po_line(db, actor, order_code, str(row["sku"]), int(row["packs"]))
            db.execute(
                "UPDATE purchase_plan_lines SET status = 'converted',"
                " purchase_order_id = ? WHERE id = ?",
                (order["id"], row["id"]),
            )
        drafted.append(
            {
                "purchase_order_code": order_code,
                "supplier_code": supplier_code,
                "lines": len(by_supplier[supplier_code]),
                "estimated_cost_cents": sum(
                    int(row["estimated_cost_cents"]) for row in by_supplier[supplier_code]
                ),
            }
        )
    remaining = db.query_one(
        "SELECT COUNT(*) AS n FROM purchase_plan_lines WHERE plan_id = ? AND status = 'approved'",
        (plan["id"],),
    )
    skipped = int(remaining["n"]) if remaining else 0
    if skipped == 0:
        db.execute("UPDATE purchase_plans SET status = 'converted' WHERE id = ?", (plan["id"],))
    db.audit(
        actor,
        "purchase_plan.convert",
        "purchase_plan",
        int(plan["id"]),
        {"orders": len(drafted), "skipped_lines": skipped},
    )
    return {**get_plan(db, code), "drafted_orders": drafted, "skipped_lines": skipped}


@mutation
def cancel_plan(db: Database, actor: str, code: str, reason: str = "") -> Row:
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), "cancelled", _TRANSITIONS, "purchase plan", code)
    converted = db.query_one(
        "SELECT COUNT(*) AS n FROM purchase_plan_lines WHERE plan_id = ? AND status = 'converted'",
        (plan["id"],),
    )
    if converted and int(converted["n"]) > 0:
        raise ConflictError(
            f"plan {code} has {converted['n']} converted line(s); it cannot be cancelled"
        )
    db.execute(
        "UPDATE purchase_plans SET status = 'cancelled', notes = ? WHERE id = ?",
        (v.optional_text(reason, "reason") or plan["notes"], plan["id"]),
    )
    db.audit(actor, "purchase_plan.cancel", "purchase_plan", int(plan["id"]), {"code": code})
    return get_plan(db, code)


def overdue_plan_lines(db: Database, as_of: str) -> list[Row]:
    """Approved lines whose order-by date has passed unconverted."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        f"{_LINE_SELECT} JOIN purchase_plans pp ON pp.id = l.plan_id"
        " WHERE l.status = 'approved' AND l.order_by_on < ?"
        " ORDER BY l.order_by_on, c.code",
        (on.isoformat(),),
    )
    # _LINE_SELECT has no plan code; fetch codes for the plans present
    # in one query rather than one per line.
    codes = {
        int(row["id"]): str(row["code"])
        for row in db.query(
            "SELECT id, code FROM purchase_plans WHERE id IN"
            " (SELECT plan_id FROM purchase_plan_lines WHERE status = 'approved')"
        )
    }
    return [
        {
            **row,
            "plan_code": codes.get(int(row["plan_id"]), ""),
            "days_overdue": (on - v.parse_date(str(row["order_by_on"]))).days,
        }
        for row in rows
    ]
