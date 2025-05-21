"""Paying consumer orders: points burn and exact split payment.

A points burn discounts the subtotal before tax (one cent per
point, whole hundreds, at least 500, at most half the subtotal).
Payment may split across till cash, card with a reference, and
subscription credits at the plan's credit value -- never more
than the amount due, so an order cannot be overpaid into a
hidden liability. Cash and card payments earn loyalty points;
credit payments do not, the credits were already bought.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.retail_common import (
    PAY_TENDERS,
    POINTS_BURN_CAP_BPS,
    POINTS_BURN_MIN,
    audit,
    bps_of,
    insert_child_row,
    parse_day,
    require_cents,
    require_count,
    stamp,
)
from linenloop.retail_loyalty import apply_points, earn_for_spend
from linenloop.retail_members import get_member_row
from linenloop.retail_orders import get_order, get_order_row, recompute_order
from linenloop.retail_subscriptions import apply_credits, get_subscription
from linenloop.retail_tills import require_open_till


@mutation
def burn_points(
    db: Database, actor: str, code: str, points: int, on_date: str
) -> dict[str, object]:
    """Burn loyalty points as a pre-tax discount, exactly capped."""
    order = get_order_row(db, code)
    if order["status"] not in ("placed", "received"):
        raise StateError(f"order {code} is {order['status']}; points burn before washing")
    if int(order["paid_cents"]) > 0:
        raise StateError(f"order {code} is already part-paid; discount before payment")
    if int(order["points_burned"]) > 0:
        raise StateError(f"order {code} already burned points; one burn per order")
    checked = require_count(points, "points", 1)
    if checked < POINTS_BURN_MIN or checked % 100:
        raise ValidationError(f"points burn in whole hundreds from {POINTS_BURN_MIN}: {checked}")
    cap = bps_of(int(order["subtotal_cents"]), POINTS_BURN_CAP_BPS)
    if checked > cap:
        raise ValidationError(
            f"burn of {checked} points exceeds the {cap}-cent cap"
            f" (half the subtotal) on order {code}"
        )
    parse_day(on_date, "on")
    member = get_member_row(db, str(order["member_code"]))
    if member["status"] != "active":
        raise StateError(f"member {order['member_code']} is {member['status']}")
    apply_points(db, actor, member, "burn", -checked, on_date.strip(), f"order-{code}")
    db.execute(
        "UPDATE retail_orders SET discount_cents = ?, points_burned = ? WHERE id = ?",
        (checked, checked, order["id"]),
    )
    order["discount_cents"] = checked
    recompute_order(db, order)
    return get_order(db, code)


@mutation
def pay_order(
    db: Database,
    actor: str,
    code: str,
    tender: str,
    amount_cents: int,
    credits: int,
    till_code: str,
    subscription_code: str,
    on_date: str,
    reference: str = "",
) -> dict[str, object]:
    """Pay some or all of the amount due, never a cent more."""
    order = get_order_row(db, code)
    if order["status"] in ("collected", "cancelled"):
        raise StateError(f"order {code} is {order['status']}; it cannot take payment")
    tender = v.require_choice(tender, PAY_TENDERS, "tender")
    parse_day(on_date, "on")
    due = int(order["total_cents"]) - int(order["paid_cents"])
    if due <= 0:
        raise StateError(f"order {code} has nothing due")
    till_id: int | None = None
    subscription_id: int | None = None
    credits_used = 0
    if tender == "credits":
        if not subscription_code.strip():
            raise ValidationError("paying with credits names the subscription")
        subscription = get_subscription(db, subscription_code.strip())
        if subscription["status"] != "active":
            raise StateError(
                f"subscription {subscription_code} is {subscription['status']};"
                " credits spend only while active"
            )
        if int(subscription["member_id"]) != int(order["member_id"]):
            raise ValidationError("subscription credits belong to another member")
        credits_used = require_count(credits, "credits", 1)
        amount = credits_used * int(subscription["credit_value_cents"])
        if amount > due:
            raise ValidationError(
                f"{credits_used} credits are worth {amount} cents, more than"
                f" the {due} cents due on order {code}; spend fewer credits"
            )
        apply_credits(
            db, actor, subscription, "use", -credits_used, on_date.strip(), f"order-{code}"
        )
        subscription_id = int(subscription["id"])
    else:
        amount = require_cents(amount_cents, "amount", 1)
        if amount > due:
            raise ValidationError(
                f"payment of {amount} cents exceeds the {due} cents due on order {code}"
            )
        if tender == "cash":
            if not till_code.strip():
                raise ValidationError("cash payment names the open till session")
            till_id = int(require_open_till(db, till_code.strip(), int(order["store_id"]))["id"])
        elif not reference.strip():
            raise ValidationError("card payment needs its processor reference")
    insert_child_row(
        db,
        "retail_order_payments",
        {
            "order_id": order["id"],
            "till_session_id": till_id,
            "subscription_id": subscription_id,
            "tender": tender,
            "amount_cents": amount,
            "credits_used": credits_used,
            "on_date": on_date.strip(),
            "reference": v.optional_text(reference, "reference", 100),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    points = 0
    if tender in ("cash", "card"):
        member = get_member_row(db, str(order["member_code"]))
        if member["status"] == "active":
            points = earn_for_spend(db, actor, member, amount, on_date.strip(), f"order-{code}")
    db.execute(
        "UPDATE retail_orders SET paid_cents = paid_cents + ?,"
        " points_earned = points_earned + ?, credits_used = credits_used + ?"
        " WHERE id = ?",
        (amount, points, credits_used, order["id"]),
    )
    audit(
        db,
        actor,
        "retail_order.pay",
        "retail_order",
        int(order["id"]),
        {"code": code, "tender": tender, "amount_cents": amount, "credits": credits_used},
    )
    return {**get_order(db, code), "points_earned_this_payment": points}
