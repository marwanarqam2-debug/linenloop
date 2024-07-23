"""Student laundry subscriptions and credits.

A plan states its price, credits per period, period length, rollover
cap and overage price -- all explicit, none defaulted. A subscription
binds one student to one plan for stated dates; credits move only
through the ledger (grant/use/expire/adjust), the balance is derived
from it, and it can never go negative: using credits nobody granted
is refused, not overdrawn. Rollover on grant is capped by the plan,
with the expired excess written as its own ledger line so the
student can see where credits went.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import (
    date_range,
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
    require_active,
    require_cents,
    require_strict_int,
    set_coded_status,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import list_select

PLAN_STATUSES = ("active", "retired")
SUBSCRIPTION_STATUSES = ("active", "paused", "cancelled", "expired")
LEDGER_KINDS = ("grant", "use", "expire", "adjust", "refund")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "cancelled", "expired"),
    "paused": ("active", "cancelled", "expired"),
    "cancelled": (),
    "expired": (),
}
_PLAN_SELECT = (
    "SELECT p.*, i.code AS institution_code FROM careedu_plans p"
    " JOIN careedu_institutions i ON i.id = p.institution_id"
)
_SUB_SELECT = (
    "SELECT s.*, p.code AS person_code, pl.code AS plan_code,"
    " COALESCE((SELECT SUM(credits) FROM careedu_credit_ledger l"
    " WHERE l.subscription_id = s.id), 0) AS credit_balance"
    " FROM careedu_subscriptions s JOIN careedu_people p ON p.id = s.person_id"
    " JOIN careedu_plans pl ON pl.id = s.plan_id"
)


@mutation
def add_plan(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    name: str,
    price_cents: int,
    credits_per_period: int,
    period_days: int,
    rollover_cap: int,
    overage_cents: int,
) -> Row:
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    credits = require_strict_int(credits_per_period, "credits per period", 1, 100000)
    cap = require_strict_int(rollover_cap, "rollover cap", 0, 100000)
    if cap > credits:
        raise ConflictError("rollover cap must not exceed credits per period")
    insert_coded(
        db,
        actor,
        "careedu_plans",
        "careedu_plan",
        code,
        {
            "institution_id": int(institution["id"]),
            "name": v.require_text(name, "name"),
            "price_cents": require_cents(price_cents, "plan price", minimum=0),
            "credits_per_period": credits,
            "period_days": require_strict_int(period_days, "period days", 1, 366),
            "rollover_cap": cap,
            "overage_cents": require_cents(overage_cents, "overage price", minimum=0),
        },
    )
    return fetch_coded(db, "careedu_plans", code, "plan", _PLAN_SELECT + " WHERE p.code = ?")


def list_plans(db: Database, institution_code: str | None = None, limit: int = 500) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    return list_select(db, _PLAN_SELECT, "p.code", limit, ("p.institution_id", institution_id))


@mutation
def add_subscription(
    db: Database,
    actor: str,
    code: str,
    person_code: str,
    plan_code: str,
    starts_on: str,
    ends_on: str,
) -> Row:
    """Subscribe a student; one live subscription per person at a time."""
    code = v.require_code(code)
    person = fetch_person(db, person_code)
    require_active(person, "person", person_code)
    plan = fetch_coded(db, "careedu_plans", plan_code, "plan")
    if str(plan["status"]) != "active":
        raise ConflictError(f"plan {plan_code} is {plan['status']}, not active")
    if int(plan["institution_id"]) != int(person["institution_id"]):
        raise ConflictError(f"plan {plan_code} is not offered at the person's institution")
    live = db.query_one(
        "SELECT code FROM careedu_subscriptions WHERE person_id = ?"
        " AND status IN ('active', 'paused')",
        (person["id"],),
    )
    if live:
        raise ConflictError(f"person {person_code} already holds subscription {live['code']}")
    starts, ends = date_range(starts_on, ends_on, "subscription")
    if (ends - starts).days + 1 < int(plan["period_days"]):
        raise ConflictError(
            f"subscription span is shorter than the plan period of {plan['period_days']} days"
        )
    insert_coded(
        db,
        actor,
        "careedu_subscriptions",
        "careedu_subscription",
        code,
        {
            "person_id": int(person["id"]),
            "plan_id": int(plan["id"]),
            "starts_on": starts.isoformat(),
            "ends_on": ends.isoformat(),
        },
    )
    return get_subscription(db, code)


def get_subscription(db: Database, code: str) -> Row:
    return fetch_coded(
        db, "careedu_subscriptions", code, "subscription", _SUB_SELECT + " WHERE s.code = ?"
    )


@mutation
def set_subscription_status(db: Database, actor: str, code: str, status: str) -> Row:
    set_coded_status(
        db,
        actor,
        "careedu_subscriptions",
        "careedu_subscription",
        code,
        status,
        SUBSCRIPTION_STATUSES,
        _TRANSITIONS,
    )
    return get_subscription(db, code)
