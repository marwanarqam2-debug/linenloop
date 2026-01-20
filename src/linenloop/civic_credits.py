"""Service credits against public KPIs.

A KPI is a framework promise in numbers: a target in basis points
(9800 is 98% on-time), a floor below which the maximum credit
applies, and that maximum as basis points of the period charge.
A measured period records the counts behind the ratio -- on-time
deliveries over deliveries, never a typed-in percentage -- and
derives the measured ratio with one rounding. The credit share is
proportional between floor and target: at or above target it is
zero, at or below floor it is the maximum, and between them it
scales with the shortfall, rounded once. The credit itself is the
share of the period charge, rounded once. Crediting or waiving a
breach is second-person against whoever recorded the measurement,
and a waived credit stays on the record as waived, because the
breach still happened.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import (
    bps_share,
    ratio_bps,
    require_bps,
    require_cents,
    require_count,
    require_second_person,
    round_div,
    stamp,
)
from linenloop.civic_frameworks import require_framework
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

METRIC_KINDS = ("on_time", "fill_rate", "quality", "turnaround", "complaints")
PERIOD_STATUSES = ("recorded", "credited", "waived")
_PERIOD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("credited", "waived"),
    "credited": (),
    "waived": (),
}

_KPI_SELECT = (
    "SELECT x.*, f.code AS framework_code FROM civic_kpis x"
    " JOIN civic_frameworks f ON f.id = x.framework_id"
)
_PERIOD_SELECT = (
    "SELECT x.*, k.code AS kpi_code, k.name AS kpi_name,"
    " k.target_bps AS target_bps, k.floor_bps AS floor_bps,"
    " k.max_credit_bps AS max_credit_bps, f.code AS framework_code"
    " FROM civic_kpi_periods x JOIN civic_kpis k ON k.id = x.kpi_id"
    " JOIN civic_frameworks f ON f.id = k.framework_id"
)


@mutation
def add_kpi(
    db: Database,
    actor: str,
    code: str,
    framework_code: str,
    name: str,
    metric_kind: str,
    target_bps: int,
    max_credit_bps: int,
    floor_bps: int = 0,
) -> Row:
    code = v.require_code(code, "KPI code")
    target = require_bps(target_bps, "target bps")
    floor = require_bps(floor_bps, "floor bps")
    maximum = require_bps(max_credit_bps, "max credit bps")
    if target == 0:
        raise ValidationError("target bps must be at least 1: a 0% target promises nothing")
    if floor >= target:
        raise ValidationError(
            f"floor bps {floor} must sit below target bps {target}; the credit scale needs a span"
        )
    if maximum == 0:
        raise ValidationError("max credit bps must be at least 1: a breach must cost something")
    framework = require_framework(db, framework_code)
    create_coded(
        db,
        actor,
        "civic_kpis",
        "civic_kpi",
        "KPI",
        {
            "code": code,
            "framework_id": int(framework["id"]),
            "name": v.require_text(name, "KPI name"),
            "metric_kind": v.require_choice(metric_kind, METRIC_KINDS, "metric kind"),
            "target_bps": target,
            "floor_bps": floor,
            "max_credit_bps": maximum,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return fetch_coded_row(db, _KPI_SELECT, code, "KPI")


def credit_share_bps(
    measured_bps: int, target_bps: int, floor_bps: int, max_credit_bps: int
) -> int:
    """The credit share for one measurement, proportional and capped.

    Zero at or above target, the maximum at or below floor, and
    scaled by shortfall across the floor-to-target span between,
    rounded once -- so a period halfway down the span earns half
    the maximum credit, to the basis point.
    """
    if measured_bps >= target_bps:
        return 0
    if measured_bps <= floor_bps:
        return max_credit_bps
    return round_div(max_credit_bps * (target_bps - measured_bps), target_bps - floor_bps)


@mutation
def record_period(
    db: Database,
    actor: str,
    code: str,
    kpi_code: str,
    period_start: str,
    period_end: str,
    numerator_count: int,
    denominator_count: int,
    period_charge_cents: int,
    recorded_on: str,
) -> Row:
    code = v.require_code(code, "KPI period code")
    start, end = v.parse_period(period_start, period_end)
    numerator = require_count(numerator_count, "numerator count")
    denominator = require_count(denominator_count, "denominator count", 1)
    if numerator > denominator:
        raise ValidationError(
            f"numerator {numerator} exceeds denominator {denominator};"
            " a measured share cannot pass 100%"
        )
    charge = require_cents(period_charge_cents, "period charge cents")
    recorded = v.parse_date(recorded_on, "recorded date")
    if recorded < end:
        raise ValidationError(
            f"KPI period recorded {recorded} before it ends {end}; measure it whole"
        )
    kpi = fetch_coded_row(db, _KPI_SELECT, kpi_code, "KPI")
    if kpi["status"] != "active":
        raise StateError(f"KPI {kpi_code} is {kpi['status']}; periods need an active KPI")
    duplicate = db.query_one(
        "SELECT code FROM civic_kpi_periods WHERE kpi_id = ?"
        " AND period_start = ? AND period_end = ?",
        (kpi["id"], start.isoformat(), end.isoformat()),
    )
    if duplicate:
        raise ConflictError(
            f"KPI {kpi_code} already has period {duplicate['code']}"
            f" for {start}..{end}; one measurement per period"
        )
    measured = ratio_bps(numerator, denominator)
    shortfall = max(0, int(kpi["target_bps"]) - measured)
    share = credit_share_bps(
        measured, int(kpi["target_bps"]), int(kpi["floor_bps"]), int(kpi["max_credit_bps"])
    )
    create_coded(
        db,
        actor,
        "civic_kpi_periods",
        "civic_kpi_period",
        "KPI period",
        {
            "code": code,
            "kpi_id": int(kpi["id"]),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "numerator_count": numerator,
            "denominator_count": denominator,
            "measured_bps": measured,
            "shortfall_bps": shortfall,
            "credit_bps": share,
            "period_charge_cents": charge,
            "credit_cents": bps_share(charge, share),
            "recorded_by": actor,
            "recorded_on": recorded.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_period(db, code)


def get_period(db: Database, code: str) -> Row:
    period = fetch_coded_row(db, _PERIOD_SELECT, code, "KPI period")
    period["breached"] = int(period["measured_bps"]) < int(period["target_bps"])
    return period


def list_periods(
    db: Database,
    kpi_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PERIOD_STATUSES)
    rows = list_select(
        db,
        _PERIOD_SELECT,
        "x.period_end, x.code",
        limit,
        ("k.code", kpi_code or None),
        ("x.status", cleaned),
    )
    for row in rows:
        row["breached"] = int(row["measured_bps"]) < int(row["target_bps"])
    return rows


@mutation
def decide_credit(db: Database, actor: str, code: str, decision: str, on: str) -> Row:
    """Credit or waive a recorded breach, second-person."""
    target = v.require_choice(decision, ("credited", "waived"), "credit decision")
    day = v.parse_date(on, "decided date").isoformat()
    period = get_period(db, code)
    if int(period["credit_cents"]) == 0:
        raise ConflictError(
            f"KPI period {code} earned no credit; there is nothing to {target[:-1]}"
        )
    require_second_person(actor, str(period["recorded_by"]), f"KPI period {code} decision")
    move_status(
        db,
        actor,
        "civic_kpi_periods",
        "civic_kpi_period",
        "KPI period",
        period,
        target,
        _PERIOD_TRANSITIONS,
        extra={"decided_by": actor, "decided_on": day},
    )
    return get_period(db, code)
