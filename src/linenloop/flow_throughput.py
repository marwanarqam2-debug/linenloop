"""Throughput accounting: T, I and OE in integer cents.

Throughput is revenue minus truly variable cost; net profit is T
minus operating expense; ROI and inventory turns are exact ratios;
throughput per constraint hour ranks decisions when the constraint
is scarce. Finalising is second-person and freezes the period.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.arithmetic import round_fraction
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_common import (
    ratio_bps,
    require_cents,
)
from linenloop.flow_networks import get_network, get_node, optional_network_id, require_network
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)

PERIOD_STATUSES = ("draft", "finalised")
_PERIOD_TRANSITIONS: dict[str, tuple[str, ...]] = {"draft": ("finalised",), "finalised": ()}
_PERIOD_SELECT = (
    "SELECT x.*, n.code AS network_code, c.code AS constraint_code"
    " FROM flow_throughput_periods x JOIN flow_networks n ON n.id = x.network_id"
    " LEFT JOIN flow_nodes c ON c.id = x.constraint_node_id"
)


def get_period(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PERIOD_SELECT, code, "throughput period")


def list_periods(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PERIOD_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _PERIOD_SELECT,
        "x.period_start, x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


@mutation
def add_period(
    db: Database,
    actor: str,
    code: str,
    network: str,
    period_start: str,
    period_end: str,
    revenue_cents: int,
    truly_variable_cents: int,
    inventory_cents: int,
    operating_expense_cents: int,
    investment_cents: int,
    constraint_node: str = "",
) -> Row:
    code = v.require_code(code, "throughput period code")
    parent = require_network(db, network)
    start, end = v.parse_period(period_start, period_end)
    revenue = require_cents(revenue_cents, "revenue cents")
    variable = require_cents(truly_variable_cents, "truly variable cents")
    if variable > revenue:
        raise ConflictError("truly variable cost exceeds revenue; throughput would be negative")
    inventory = require_cents(inventory_cents, "inventory cents")
    expense = require_cents(operating_expense_cents, "operating expense cents")
    investment = require_cents(investment_cents, "investment cents", 1)
    throughput = revenue - variable
    net_profit = throughput - expense
    constraint_id: int | None = None
    per_hour_milli = 0
    if constraint_node.strip():
        constraint = get_node(db, constraint_node)
        if int(constraint["network_id"]) != int(parent["id"]):
            raise ConflictError(f"flow node {constraint_node} is not in network {network}")
        constraint_id = int(constraint["id"])
        days = (end - start).days + 1
        constraint_minutes = int(constraint["operating_minutes_per_day"]) * days
        # Milli-cents per constraint hour, exact: T over hours.
        per_hour_milli = round_fraction(Fraction(throughput * 1000 * 60, constraint_minutes))
    create_coded(
        db,
        actor,
        "flow_throughput_periods",
        "flow_throughput_period",
        "throughput period",
        {
            "code": code,
            "network_id": parent["id"],
            "constraint_node_id": constraint_id,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "revenue_cents": revenue,
            "truly_variable_cents": variable,
            "throughput_cents": throughput,
            "inventory_cents": inventory,
            "operating_expense_cents": expense,
            "investment_cents": investment,
            "net_profit_cents": net_profit,
            "roi_bps": ratio_bps(net_profit, investment),
            "inventory_turns_milli": (
                round_fraction(Fraction(throughput * 1000, inventory)) if inventory else 0
            ),
            "throughput_per_constraint_hour_milli_cents": per_hour_milli,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "throughput_cents": throughput},
    )
    return get_period(db, code)


@mutation
def finalise_period(db: Database, actor: str, code: str, on: str) -> Row:
    period = get_period(db, code)
    require_second_person(actor, str(period["created_by"]), f"finalising period {code}")
    day = v.parse_date(on, "finalisation date")
    if day.isoformat() < str(period["period_end"]):
        raise StateError(f"throughput period {code} cannot finalise before it ends")
    move_status(
        db,
        actor,
        "flow_throughput_periods",
        "flow_throughput_period",
        "throughput period",
        period,
        "finalised",
        _PERIOD_TRANSITIONS,
        extra={"finalised_by": actor, "finalised_on": day.isoformat()},
    )
    return get_period(db, code)


def throughput_report(db: Database, network: str, period_start: str, period_end: str) -> Row:
    """Finalised T/I/OE totals for a network over a window."""
    parent = get_network(db, network)
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS periods,"
        " COALESCE(SUM(throughput_cents), 0) AS throughput,"
        " COALESCE(SUM(operating_expense_cents), 0) AS expense,"
        " COALESCE(SUM(net_profit_cents), 0) AS profit,"
        " COALESCE(SUM(inventory_cents), 0) AS inventory"
        " FROM flow_throughput_periods WHERE network_id = ? AND status = 'finalised'"
        " AND period_start >= ? AND period_end <= ?",
        (parent["id"], start.isoformat(), end.isoformat()),
    )
    if row is None:  # just-inserted row vanished: broken invariant
        raise StateError("flow row vanished after insert")
    throughput = int(row["throughput"])
    expense = int(row["expense"])
    return {
        "network_code": network,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "finalised_periods": int(row["periods"]),
        "throughput_cents": throughput,
        "operating_expense_cents": expense,
        "net_profit_cents": int(row["profit"]),
        "inventory_cents": int(row["inventory"]),
        "throughput_to_expense_bps": ratio_bps(throughput, expense) if expense else 0,
        "profitable": int(row["profit"]) > 0,
    }
