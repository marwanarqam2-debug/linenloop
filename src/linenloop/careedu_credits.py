"""Subscription credits: grant, use, adjust, liability.

Credits move only through the ledger; the balance is derived from it
and can never go negative. Rollover on grant is capped by the plan,
with the expired excess written as its own ledger line.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import round_div
from linenloop.careedu_common import fetch_coded, insert_row, require_strict_int
from linenloop.careedu_subscriptions import get_subscription
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import list_child_rows


def _ledger(
    db: Database,
    actor: str,
    subscription_id: int,
    kind: str,
    credits: int,
    occurred_on: str,
    reference: str,
) -> int:
    return insert_row(
        db,
        actor,
        "careedu_credit_ledger",
        "careedu_credit",
        f"careedu_credit.{kind}",
        {
            "subscription_id": subscription_id,
            "kind": kind,
            "credits": credits,
            "occurred_on": occurred_on,
            "reference": v.optional_text(reference, "reference", 64),
            "actor": actor,
            "created_at": utc_now(),
        },
        {"kind": kind, "credits": credits},
    )


def _require_live(subscription: Row, code: str, on: str) -> None:
    if str(subscription["status"]) != "active":
        raise ConflictError(f"subscription {code} is {subscription['status']}, not active")
    if not (str(subscription["starts_on"]) <= on <= str(subscription["ends_on"])):
        raise ConflictError(
            f"date {on} is outside subscription {code}"
            f" ({subscription['starts_on']} to {subscription['ends_on']})"
        )


@mutation
def grant_credits(
    db: Database, actor: str, code: str, credits: int, occurred_on: str, reference: str
) -> Row:
    """Grant a period's credits, expiring balance above the rollover cap.

    The grant must be the plan's stated credits -- a different number
    is a different product, so it conflicts rather than quietly
    minting or shorting credits.
    """
    subscription = get_subscription(db, code)
    day = v.parse_date(occurred_on, "grant date").isoformat()
    _require_live(subscription, code, day)
    plan = fetch_coded(db, "careedu_plans", str(subscription["plan_code"]), "plan")
    amount = require_strict_int(credits, "credits", 1, 100000)
    if amount != int(plan["credits_per_period"]):
        raise ConflictError(
            f"plan grants {plan['credits_per_period']} credits per period, not {amount}"
        )
    balance = int(subscription["credit_balance"])
    excess = balance - int(plan["rollover_cap"])
    if excess > 0:
        _ledger(db, actor, int(subscription["id"]), "expire", -excess, day, "rollover cap")
    _ledger(db, actor, int(subscription["id"]), "grant", amount, day, reference)
    return get_subscription(db, code)


@mutation
def use_credits(
    db: Database, actor: str, code: str, credits: int, occurred_on: str, reference: str
) -> Row:
    """Spend credits; insufficient balance refuses with the shortfall named.

    The caller prices the shortfall at the plan's overage rate (see
    :func:`overage_quote`) and charges it -- credits never overdraw.
    """
    subscription = get_subscription(db, code)
    day = v.parse_date(occurred_on, "use date").isoformat()
    _require_live(subscription, code, day)
    amount = require_strict_int(credits, "credits", 1, 100000)
    balance = int(subscription["credit_balance"])
    if amount > balance:
        raise ConflictError(f"subscription {code} holds {balance} credits, cannot use {amount}")
    _ledger(db, actor, int(subscription["id"]), "use", -amount, day, reference)
    return get_subscription(db, code)


@mutation
def adjust_credits(
    db: Database, actor: str, code: str, credits: int, occurred_on: str, reference: str
) -> Row:
    """Correct a balance by a signed amount, reason required, never negative."""
    subscription = get_subscription(db, code)
    day = v.parse_date(occurred_on, "adjustment date").isoformat()
    amount = require_strict_int(credits, "credits", -100000, 100000)
    if amount == 0:
        raise ConflictError("a zero adjustment changes nothing; state a real correction")
    if not reference.strip():
        raise ConflictError("a credit adjustment needs a stated reason as its reference")
    if int(subscription["credit_balance"]) + amount < 0:
        raise ConflictError("adjustment would take the credit balance below zero")
    _ledger(db, actor, int(subscription["id"]), "adjust", amount, day, reference)
    return get_subscription(db, code)


def credit_balance(db: Database, code: str) -> dict[str, object]:
    subscription = get_subscription(db, code)
    plan = fetch_coded(db, "careedu_plans", str(subscription["plan_code"]), "plan")
    balance = int(subscription["credit_balance"])
    return {
        "subscription_code": code,
        "person_code": str(subscription["person_code"]),
        "plan_code": str(subscription["plan_code"]),
        "status": str(subscription["status"]),
        "credit_balance": balance,
        "rollover_cap": int(plan["rollover_cap"]),
        "overage_cents": int(plan["overage_cents"]),
        "liability_cents": liability_cents(balance, plan),
    }


def liability_cents(balance: int, plan: Row) -> int:
    """Unused credits valued at the plan's per-credit price, exact.

    price * balance / credits-per-period, half away from zero once.
    """
    return round_div(int(plan["price_cents"]) * balance, int(plan["credits_per_period"]))


def overage_quote(db: Database, code: str, credits_wanted: int) -> dict[str, object]:
    """Price a wash run against balance: covered credits plus overage cents."""
    subscription = get_subscription(db, code)
    plan = fetch_coded(db, "careedu_plans", str(subscription["plan_code"]), "plan")
    wanted = require_strict_int(credits_wanted, "credits wanted", 1, 100000)
    balance = int(subscription["credit_balance"])
    covered = min(balance, wanted)
    shortfall = wanted - covered
    return {
        "subscription_code": code,
        "credits_wanted": wanted,
        "credits_covered": covered,
        "shortfall_credits": shortfall,
        "overage_cents": shortfall * int(plan["overage_cents"]),
    }


def list_credit_ledger(db: Database, code: str, limit: int = 500) -> list[Row]:
    subscription = get_subscription(db, code)
    return list_child_rows(
        db, "careedu_credit_ledger", "subscription_id", int(subscription["id"]), limit
    )
