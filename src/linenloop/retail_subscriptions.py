"""Wash-and-fold subscriptions and their credit ledger.

Renewal: unused credits roll over only to the plan cap, the rest
expire on a named ledger row, the new grant lands, and the period
advances from the old end -- a late renewal buys no free days.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.retail_common import (
    SUBSCRIPTION_STATUSES,
    add_days,
    audit,
    create_row,
    date_text,
    get_row,
    insert_child_row,
    parse_day,
    require_signed,
    stamp,
)
from linenloop.retail_members import require_active_member
from linenloop.retail_plans import get_plan
from linenloop.retail_stores import require_active_store

_SELECT = (
    "SELECT x.*, m.code AS member_code, p.code AS plan_code, p.credits_per_period,"
    " p.rollover_cap_credits, p.credit_value_cents, p.period_days, s.code AS store_code"
    " FROM retail_subscriptions x JOIN retail_members m ON m.id = x.member_id"
    " JOIN retail_plans p ON p.id = x.plan_id JOIN retail_stores s ON s.id = x.store_id"
)
_TRANSITIONS = {
    "active": ("paused", "cancelled"),
    "paused": ("active", "cancelled"),
    "cancelled": (),
}


def get_subscription(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "subscription")


def apply_credits(
    db: Database,
    actor: str,
    subscription: Row,
    kind: str,
    credits: int,
    on_date: str,
    reference: str,
    reason: str = "",
) -> int:
    """Append one credit-ledger row and move the mirror balance."""
    if credits == 0:
        return int(subscription["credits_balance"])
    balance = int(subscription["credits_balance"]) + credits
    if balance < 0:
        raise ValidationError(
            f"subscription {subscription['code']} holds"
            f" {subscription['credits_balance']} credits; {credits} would overdraw it"
        )
    insert_child_row(
        db,
        "retail_credit_ledger",
        {
            "subscription_id": subscription["id"],
            "kind": kind,
            "credits": credits,
            "balance_after": balance,
            "on_date": on_date,
            "reference": v.require_text(reference, "reference", 100),
            "reason": v.optional_text(reason, "reason", 500),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE retail_subscriptions SET credits_balance = ? WHERE id = ?",
        (balance, subscription["id"]),
    )
    subscription["credits_balance"] = balance
    audit(
        db,
        actor,
        f"retail_credit.{kind}",
        "retail_subscription",
        int(subscription["id"]),
        {"code": subscription["code"], "credits": credits, "balance_after": balance},
    )
    return balance


@mutation
def add_subscription(
    db: Database,
    actor: str,
    code: str,
    member_code: str,
    plan_code: str,
    store_code: str,
    started_on: str,
) -> dict[str, object]:
    """Subscribe a member, grant period one, state the charge."""
    code = v.require_code(code, "subscription code")
    member = require_active_member(db, member_code)
    plan = get_plan(db, plan_code)
    if plan["status"] != "active":
        raise StateError(f"plan {plan_code} is {plan['status']}; new subscriptions need it active")
    store = require_active_store(db, store_code)
    start = parse_day(started_on, "started on")
    end = add_days(start, int(plan["period_days"]))
    create_row(
        db,
        actor,
        "retail_subscriptions",
        "retail_subscription",
        "subscription",
        {
            "code": code,
            "member_id": member["id"],
            "plan_id": plan["id"],
            "store_id": store["id"],
            "status": "active",
            "started_on": date_text(start),
            "period_start": date_text(start),
            "period_end": date_text(end),
            "price_cents": plan["price_cents"],
            "credits_balance": 0,
            "renewals": 0,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "member": member_code, "plan": plan_code},
    )
    subscription = get_subscription(db, code)
    apply_credits(
        db,
        actor,
        subscription,
        "grant",
        int(plan["credits_per_period"]),
        date_text(start),
        f"grant-{code}-0",
        "first period grant",
    )
    return {**get_subscription(db, code), "charge_cents": int(plan["price_cents"])}


@mutation
def renew_subscription(db: Database, actor: str, code: str, on_date: str) -> dict[str, object]:
    """Renew at period end: cap rollover, expire excess, grant anew."""
    subscription = get_subscription(db, code)
    if subscription["status"] != "active":
        raise StateError(f"subscription {code} is {subscription['status']}; only active ones renew")
    on = parse_day(on_date, "on")
    period_end = parse_day(str(subscription["period_end"]), "period end")
    if on < period_end:
        raise ValidationError(
            f"subscription {code} runs to {subscription['period_end']};"
            " renewal before period end would double-grant credits"
        )
    balance = int(subscription["credits_balance"])
    cap = int(subscription["rollover_cap_credits"])
    rolled = min(balance, cap)
    expired = balance - rolled
    if expired:
        apply_credits(
            db,
            actor,
            subscription,
            "expire",
            -expired,
            date_text(on),
            f"expire-{code}-{subscription['renewals']}",
            f"unused credits above rollover cap {cap}",
        )
    grant = int(subscription["credits_per_period"])
    renewals = int(subscription["renewals"]) + 1
    apply_credits(
        db,
        actor,
        subscription,
        "grant",
        grant,
        date_text(on),
        f"grant-{code}-{renewals}",
        "renewal grant",
    )
    new_end = add_days(period_end, int(subscription["period_days"]))
    db.execute(
        "UPDATE retail_subscriptions SET period_start = ?, period_end = ?,"
        " renewals = ? WHERE id = ?",
        (date_text(period_end), date_text(new_end), renewals, subscription["id"]),
    )
    audit(
        db,
        actor,
        "retail_subscription.renew",
        "retail_subscription",
        int(subscription["id"]),
        {"code": code, "rolled_over": rolled, "expired": expired, "granted": grant},
    )
    return {
        **get_subscription(db, code),
        "rolled_over_credits": rolled,
        "expired_credits": expired,
        "granted_credits": grant,
        "charge_cents": int(subscription["price_cents"]),
    }


@mutation
def set_subscription_status(
    db: Database, actor: str, code: str, status: str, on_date: str, reason: str = ""
) -> Row:
    """Pause, resume or cancel; cancelling expires the balance."""
    status = v.require_choice(status, SUBSCRIPTION_STATUSES, "status")
    subscription = get_subscription(db, code)
    current = str(subscription["status"])
    if status == current:
        raise StateError(f"subscription {code} is already {status}")
    if status not in _TRANSITIONS[current]:
        raise StateError(f"subscription {code} cannot move from {current} to {status}")
    parse_day(on_date, "on")
    if status == "cancelled":
        if not reason.strip():
            raise ValidationError("cancelling a subscription needs a reason")
        balance = int(subscription["credits_balance"])
        if balance:
            apply_credits(
                db,
                actor,
                subscription,
                "expire",
                -balance,
                on_date.strip(),
                f"cancel-{code}",
                "balance expired on cancellation",
            )
    db.execute(
        "UPDATE retail_subscriptions SET status = ?, cancelled_reason = ? WHERE id = ?",
        (
            status,
            v.optional_text(reason, "reason", 500) if status == "cancelled" else "",
            subscription["id"],
        ),
    )
    audit(
        db,
        actor,
        "retail_subscription.status",
        "retail_subscription",
        int(subscription["id"]),
        {"code": code, "from": current, "to": status},
    )
    return get_subscription(db, code)


@mutation
def adjust_credits(
    db: Database, actor: str, code: str, credits: int, on_date: str, reference: str, reason: str
) -> dict[str, object]:
    """Goodwill or correction credits, signed, with a reason."""
    subscription = get_subscription(db, code)
    if subscription["status"] == "cancelled":
        raise StateError(f"subscription {code} is cancelled; credits cannot move")
    checked = require_signed(credits, "credits")
    parse_day(on_date, "on")
    if not reason.strip():
        raise ValidationError("adjusting credits needs a reason")
    apply_credits(db, actor, subscription, "adjust", checked, on_date.strip(), reference, reason)
    return credit_statement(db, code)


def credit_statement(db: Database, code: str) -> dict[str, object]:
    """The credit ledger and its mirror, reconciled or named."""
    subscription = get_subscription(db, code)
    entries = db.query(
        "SELECT * FROM retail_credit_ledger WHERE subscription_id = ? ORDER BY id",
        (subscription["id"],),
    )
    ledger_balance = sum(int(entry["credits"]) for entry in entries)
    return {
        "subscription_code": code,
        "member_code": subscription["member_code"],
        "plan_code": subscription["plan_code"],
        "status": subscription["status"],
        "period_start": subscription["period_start"],
        "period_end": subscription["period_end"],
        "credits_balance": subscription["credits_balance"],
        "ledger_balance": ledger_balance,
        "granted_credits": sum(int(e["credits"]) for e in entries if e["kind"] == "grant"),
        "used_credits": -sum(int(e["credits"]) for e in entries if e["kind"] == "use"),
        "expired_credits": -sum(int(e["credits"]) for e in entries if e["kind"] == "expire"),
        "entries": entries,
        "reconciled": ledger_balance == int(subscription["credits_balance"]),
    }
