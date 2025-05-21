"""Wash-and-fold subscription plans.

A plan states its price per period, the period length in days, the
credits granted each period, how many unused credits may roll over
(the rest expire at renewal, exactly), and what one credit is worth
against a consumer order. Plans are immutable once created --
retiring a plan stops new subscriptions while existing ones renew
on the terms they joined, price snapshotted at subscription time.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import check_transition, record_status_change
from linenloop.retail_common import (
    PLAN_STATUSES,
    create_row,
    get_row,
    list_rows,
    require_cents,
    require_count,
    stamp,
)

_SELECT = "SELECT x.* FROM retail_plans x"
_TRANSITIONS = {"active": ("retired",), "retired": ()}


@mutation
def add_plan(
    db: Database,
    actor: str,
    code: str,
    name: str,
    price_cents: int,
    period_days: int,
    credits_per_period: int,
    credit_value_cents: int,
    rollover_cap_credits: int = 0,
) -> Row:
    """Define a plan; rollover cap may not exceed the grant."""
    code = v.require_code(code, "plan code")
    credits = require_count(credits_per_period, "credits per period", 1)
    cap = require_count(rollover_cap_credits, "rollover cap credits", 0)
    if cap > credits:
        raise StateError(f"rollover cap {cap} exceeds the {credits} credits granted per period")
    create_row(
        db,
        actor,
        "retail_plans",
        "retail_plan",
        "plan",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "price_cents": require_cents(price_cents, "price", 1),
            "period_days": v.require_strict_int(period_days, "period days", 1, 366),
            "credits_per_period": credits,
            "rollover_cap_credits": cap,
            "credit_value_cents": require_cents(credit_value_cents, "credit value", 1),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "credits_per_period": credits},
    )
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "plan")


def list_plans(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLAN_STATUSES)
    return list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def retire_plan(db: Database, actor: str, code: str) -> Row:
    """Retire a plan to new subscriptions; existing ones keep terms."""
    row = get_plan(db, code)
    check_transition(str(row["status"]), "retired", _TRANSITIONS, "plan", code)
    record_status_change(db, actor, "retail_plans", "retail_plan", code, row, "retired")
    return get_plan(db, code)
