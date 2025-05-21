"""Laundrette point of sale: coin-op cycles, board, overview.

Cycle sales snapshot the machine price and, for cash, the whole
coins taken; a named member earns loyalty points on the sale.
The machine board states one store-day against a 720-minute
trading day. The period overview reconciles order money, cycle
revenue by tender, till variance and the standing liabilities
(credits and points outstanding, open refund and chargeback
exposure), exiting 1 on variance, open chargebacks or overdue
ready orders.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.retail_common import (
    audit,
    insert_child_row,
    parse_day,
    ratio_bps,
    require_count,
    stamp,
)
from linenloop.retail_loyalty import earn_for_spend
from linenloop.retail_members import require_active_member
from linenloop.retail_stores import get_machine, get_store
from linenloop.retail_tills import require_open_till, till_breakdown

_CYCLE_TENDERS = ("cash", "card", "app")
_OPENING_MINUTES = 720


@mutation
def record_cycle_sale(
    db: Database,
    actor: str,
    machine_code: str,
    till_code: str,
    cycles: int,
    tender: str,
    on_date: str,
    member_code: str = "",
    reference: str = "",
) -> dict[str, object]:
    """Sell coin-op cycles through the open till at the snapshot price."""
    machine = get_machine(db, machine_code)
    if machine["status"] != "active":
        raise StateError(f"machine {machine_code} is {machine['status']}; it cannot sell cycles")
    till = require_open_till(db, till_code, int(machine["store_id"]))
    tender = v.require_choice(tender, _CYCLE_TENDERS, "tender")
    count = require_count(cycles, "cycles", 1)
    parse_day(on_date, "on")
    unit = int(machine["cycle_price_cents"])
    amount = count * unit
    coins = amount // int(machine["coin_value_cents"]) if tender == "cash" else 0
    member = require_active_member(db, member_code) if member_code.strip() else None
    sale_id = insert_child_row(
        db,
        "retail_cycle_sales",
        {
            "machine_id": machine["id"],
            "till_session_id": till["id"],
            "member_id": member["id"] if member else None,
            "cycles": count,
            "unit_price_cents": unit,
            "amount_cents": amount,
            "coins": coins,
            "tender": tender,
            "on_date": on_date.strip(),
            "reference": v.optional_text(reference, "reference", 100),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    points = 0
    if member is not None:
        points = earn_for_spend(db, actor, member, amount, on_date.strip(), f"cycle-{sale_id}")
    audit(
        db,
        actor,
        "retail_cycle_sale.create",
        "retail_machine",
        int(machine["id"]),
        {"machine": machine_code, "cycles": count, "amount_cents": amount, "tender": tender},
    )
    return {
        "sale_id": sale_id,
        "machine_code": machine_code,
        "till_code": till_code,
        "cycles": count,
        "unit_price_cents": unit,
        "amount_cents": amount,
        "coins": coins,
        "tender": tender,
        "member_code": member_code.strip(),
        "points_earned": points,
        "expected_cash_cents": till_breakdown(db, till)["expected_cash_cents"],
    }


def machine_board(db: Database, store_code: str, on_date: str) -> dict[str, object]:
    """One store-day of machines: cycles, minutes, revenue, problems.

    Utilisation is sold cycle minutes against a stated 720-minute
    trading day. Exit 1 when a machine is out of service or sold
    minutes exceed the day -- both need an operator, not silence.
    """
    store = get_store(db, store_code)
    parse_day(on_date, "on")
    machines = db.query(
        "SELECT m.code, m.kind, m.status, m.cycle_minutes,"
        " COALESCE(SUM(s.cycles), 0) AS cycles,"
        " COALESCE(SUM(s.amount_cents), 0) AS revenue_cents,"
        " COALESCE(SUM(CASE WHEN s.tender = 'cash' THEN s.amount_cents END), 0)"
        " AS cash_cents"
        " FROM retail_machines m LEFT JOIN retail_cycle_sales s"
        " ON s.machine_id = m.id AND s.on_date = ?"
        " WHERE m.store_id = ? GROUP BY m.id ORDER BY m.code",
        (on_date.strip(), store["id"]),
    )
    rows: list[dict[str, object]] = []
    problems = 0
    total_cycles = total_revenue = total_cash = 0
    for machine in machines:
        minutes = int(machine["cycles"]) * int(machine["cycle_minutes"])
        utilisation = ratio_bps(minutes, _OPENING_MINUTES)
        if machine["status"] == "out_of_service" or utilisation > 10_000:
            problems += 1
        total_cycles += int(machine["cycles"])
        total_revenue += int(machine["revenue_cents"])
        total_cash += int(machine["cash_cents"])
        rows.append(
            {
                **machine,
                "sold_minutes": minutes,
                "utilisation_bps": utilisation,
            }
        )
    return {
        "store_code": store_code,
        "on_date": on_date.strip(),
        "opening_minutes": _OPENING_MINUTES,
        "machines": rows,
        "total_cycles": total_cycles,
        "total_revenue_cents": total_revenue,
        "total_cash_cents": total_cash,
        "problem_machines": problems,
        "has_problems": problems > 0,
    }


def _one(db: Database, sql: str, params: tuple[object, ...]) -> dict[str, object]:
    row = db.query_one(sql, params)
    return dict(row) if row else {}


def _int(row: dict[str, object], key: str) -> int:
    value = row.get(key)
    return int(value) if isinstance(value, int) else 0


def retail_overview(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    start = parse_day(period_start, "period start")
    end = parse_day(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    bounds = (period_start.strip(), period_end.strip())
    orders = _one(
        db,
        "SELECT COUNT(*) AS n, COALESCE(SUM(subtotal_cents), 0) AS subtotal,"
        " COALESCE(SUM(discount_cents), 0) AS discount,"
        " COALESCE(SUM(tax_cents), 0) AS tax,"
        " COALESCE(SUM(total_cents), 0) AS total,"
        " COALESCE(SUM(paid_cents), 0) AS paid,"
        " COALESCE(SUM(refunded_cents), 0) AS refunded,"
        " COALESCE(SUM(credits_used), 0) AS credits"
        " FROM retail_orders WHERE placed_on BETWEEN ? AND ?",
        bounds,
    )
    by_status = db.query(
        "SELECT status, COUNT(*) AS n FROM retail_orders"
        " WHERE placed_on BETWEEN ? AND ? GROUP BY status ORDER BY status",
        bounds,
    )
    cycles = _one(
        db,
        "SELECT COALESCE(SUM(cycles), 0) AS cycles,"
        " COALESCE(SUM(amount_cents), 0) AS revenue,"
        " COALESCE(SUM(CASE WHEN tender = 'cash' THEN amount_cents END), 0) AS cash,"
        " COALESCE(SUM(CASE WHEN tender = 'card' THEN amount_cents END), 0) AS card,"
        " COALESCE(SUM(CASE WHEN tender = 'app' THEN amount_cents END), 0) AS app"
        " FROM retail_cycle_sales WHERE on_date BETWEEN ? AND ?",
        bounds,
    )
    tills = _one(
        db,
        "SELECT COUNT(*) AS closed,"
        " COALESCE(SUM(variance_cents), 0) AS variance,"
        " COALESCE(SUM(CASE WHEN variance_cents <> 0 THEN 1 ELSE 0 END), 0)"
        " AS variance_tills"
        " FROM retail_till_sessions WHERE status = 'closed'"
        " AND closed_on BETWEEN ? AND ?",
        bounds,
    )
    standing = _one(
        db,
        "SELECT (SELECT COALESCE(SUM(credits_balance), 0) FROM retail_subscriptions"
        " WHERE status = 'active') AS credits_outstanding,"
        " (SELECT COUNT(*) FROM retail_subscriptions WHERE status = 'active')"
        " AS active_subscriptions,"
        " (SELECT COALESCE(SUM(points_balance), 0) FROM retail_members"
        " WHERE status <> 'closed') AS points_outstanding,"
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM retail_refunds"
        " WHERE status IN ('requested','approved')) AS open_refunds,"
        " (SELECT COUNT(*) FROM retail_refunds WHERE status = 'opened')"
        " AS open_chargebacks,"
        " (SELECT COALESCE(SUM(amount_cents + fee_cents), 0) FROM retail_refunds"
        " WHERE status = 'opened') AS chargeback_exposure,"
        " (SELECT COUNT(*) FROM retail_orders WHERE status = 'ready'"
        " AND promised_on < ?) AS overdue_ready",
        (period_end.strip(),),
    )
    issues = (
        _int(tills, "variance_tills")
        + _int(standing, "open_chargebacks")
        + _int(standing, "overdue_ready")
    )
    return {
        "period_start": period_start.strip(),
        "period_end": period_end.strip(),
        "orders": _int(orders, "n"),
        "orders_by_status": by_status,
        "subtotal_cents": _int(orders, "subtotal"),
        "discount_cents": _int(orders, "discount"),
        "tax_cents": _int(orders, "tax"),
        "total_cents": _int(orders, "total"),
        "paid_cents": _int(orders, "paid"),
        "refunded_cents": _int(orders, "refunded"),
        "net_paid_cents": _int(orders, "paid") - _int(orders, "refunded"),
        "order_credits_used": _int(orders, "credits"),
        "cycle_count": _int(cycles, "cycles"),
        "cycle_revenue_cents": _int(cycles, "revenue"),
        "cycle_cash_cents": _int(cycles, "cash"),
        "cycle_card_cents": _int(cycles, "card"),
        "cycle_app_cents": _int(cycles, "app"),
        "tills_closed": _int(tills, "closed"),
        "till_variance_cents": _int(tills, "variance"),
        "variance_tills": _int(tills, "variance_tills"),
        "active_subscriptions": _int(standing, "active_subscriptions"),
        "credits_outstanding": _int(standing, "credits_outstanding"),
        "points_outstanding": _int(standing, "points_outstanding"),
        "open_refunds_cents": _int(standing, "open_refunds"),
        "open_chargebacks": _int(standing, "open_chargebacks"),
        "chargeback_exposure_cents": _int(standing, "chargeback_exposure"),
        "overdue_ready_orders": _int(standing, "overdue_ready"),
        "issues": issues,
        "has_issues": issues > 0,
    }
