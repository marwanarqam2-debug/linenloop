"""Supplier scorecards: the periodic quality counterpart to audits.

Lots and units received, defects stated as exact ppm,
deliveries on time, and optionally the period's closed audit.
Quality blends lot acceptance and unit defect-free rates; the
composite weights quality 50%, delivery 30% and audit 20%,
renormalising over quality and delivery alone when no audit
closed in the period -- an absent audit is not a zero.
Finalising is a second-person act, and one supplier has one
scorecard per period.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_audits import get_audit
from linenloop.spc_common import (
    grade_for_bps,
    ratio_bps,
    require_cents,
    require_count,
    require_second_person,
    round_div,
    stamp,
    supplier_code,
)

SCORECARD_STATUSES = ("draft", "finalised")
_CARD_SELECT = "SELECT x.* FROM spc_scorecards x"


def scorecard_figures(
    lots_received: int,
    lots_rejected: int,
    units_received: int,
    defects: int,
    deliveries: int,
    deliveries_on_time: int,
    audit_bps: int | None,
) -> dict[str, int | str]:
    """PPM, quality, delivery and composite for one scorecard."""
    ppm = round_div(defects * 1_000_000, units_received) if units_received else 0
    lot_accept_bps = ratio_bps(lots_received - lots_rejected, lots_received)
    unit_good_bps = ratio_bps(units_received - defects, units_received)
    quality_bps = round_div(lot_accept_bps + unit_good_bps, 2)
    delivery_bps = ratio_bps(deliveries_on_time, deliveries)
    if audit_bps is None:
        composite = round_div(5 * quality_bps + 3 * delivery_bps, 8)
    else:
        composite = round_div(5 * quality_bps + 3 * delivery_bps + 2 * audit_bps, 10)
    return {
        "ppm": ppm,
        "quality_bps": quality_bps,
        "delivery_bps": delivery_bps,
        "audit_bps": audit_bps or 0,
        "composite_bps": composite,
        "grade": grade_for_bps(composite),
    }


@mutation
def add_scorecard(
    db: Database,
    actor: str,
    code: str,
    supplier: str,
    period_start: str,
    period_end: str,
    lots_received: int,
    lots_rejected: int,
    units_received: int,
    defects: int,
    deliveries: int,
    deliveries_on_time: int,
    audit_code: str = "",
    cost_cents: int = 0,
) -> Row:
    code = v.require_code(code, "scorecard code")
    supplier = supplier_code(supplier)
    start, end = v.parse_period(period_start, period_end)
    lots_received = require_count(lots_received, "lots received", 1)
    lots_rejected = require_count(lots_rejected, "lots rejected", 0, lots_received)
    units_received = require_count(units_received, "units received", 1)
    defects = require_count(defects, "defects", 0, units_received)
    deliveries = require_count(deliveries, "deliveries", 1)
    deliveries_on_time = require_count(deliveries_on_time, "deliveries on time", 0, deliveries)
    audit_bps: int | None = None
    if audit_code:
        record = get_audit(db, audit_code)
        if record["supplier_code"] != supplier:
            raise ValidationError(
                f"audit {audit_code} covers supplier {record['supplier_code']}, not {supplier}"
            )
        if record["status"] != "closed":
            raise StateError(f"audit {audit_code} is {record['status']}; scorecards need closed")
        audit_bps = int(record["score_bps"])
    duplicate = db.query_one(
        "SELECT code FROM spc_scorecards WHERE supplier_code = ?"
        " AND period_start = ? AND period_end = ?",
        (supplier, start.isoformat(), end.isoformat()),
    )
    if duplicate:
        raise ConflictError(
            f"supplier {supplier} already has scorecard {duplicate['code']} for {start}..{end}"
        )
    figures = scorecard_figures(
        lots_received,
        lots_rejected,
        units_received,
        defects,
        deliveries,
        deliveries_on_time,
        audit_bps,
    )
    create_coded(
        db,
        actor,
        "spc_scorecards",
        "spc_scorecard",
        "supplier scorecard",
        {
            "code": code,
            "supplier_code": supplier,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "lots_received": lots_received,
            "lots_rejected": lots_rejected,
            "units_received": units_received,
            "defects": defects,
            "deliveries": deliveries,
            "deliveries_on_time": deliveries_on_time,
            "audit_code": audit_code.strip(),
            **figures,
            "cost_cents": require_cents(cost_cents, "cost of poor quality cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_scorecard(db, code)


def get_scorecard(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CARD_SELECT, code, "supplier scorecard")


def list_scorecards(
    db: Database,
    supplier: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SCORECARD_STATUSES)
    return list_select(
        db,
        _CARD_SELECT,
        "x.period_end, x.code",
        limit,
        ("x.supplier_code", supplier or None),
        ("x.status", cleaned),
    )


@mutation
def finalise_scorecard(db: Database, actor: str, code: str, on: str) -> Row:
    """Finalise a draft scorecard; second person only."""
    day = v.parse_date(on, "finalised on").isoformat()
    card = get_scorecard(db, code)
    require_second_person(actor, str(card["created_by"]), f"scorecard {code} finalisation")
    move_status(
        db,
        actor,
        "spc_scorecards",
        "spc_scorecard",
        "supplier scorecard",
        card,
        "finalised",
        {"draft": ("finalised",), "finalised": ()},
        extra={"finalised_by": actor, "finalised_on": day},
    )
    return get_scorecard(db, code)
