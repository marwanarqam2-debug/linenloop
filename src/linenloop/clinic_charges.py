"""Clinic charge runs: reconciled exchanges become money.
A run bills one site for one period, claiming every reconciled,
unclaimed exchange of its programmes inside the period -- billed
exactly once, released again if the run is voided. Each programme
prices exactly: delivered pieces, exchange fees, decon fees per
flagged piece, floored at its period minimum when it traded.
Surcharge then tax (basis points) are computed once on the total
and apportioned by largest remainder, so lines sum to the cent.
Approval is second-person; overlapping live runs refuse.
"""

from __future__ import annotations

from typing import TypedDict

from linenloop import validation as v
from linenloop.clinic_common import allocate_exact, bps_share, insert_child_row, require_bps, stamp
from linenloop.clinic_sites import get_site
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
)

CHARGE_STATUSES = ("draft", "approved", "settled", "void")
_CHARGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "void"),
    "approved": ("settled", "void"),
    "settled": (),
    "void": (),
}


class _ChargeLine(TypedDict):
    programme_id: int
    programme_code: str
    exchange_count: int
    piece_qty: int
    flagged_qty: int
    base_cents: int
    minimum_applied: int
    surcharge_cents: int
    tax_cents: int
    total_cents: int


_CHARGE_SELECT = (
    "SELECT x.*, s.code AS site_code FROM clinic_charge_runs x"
    " JOIN clinic_sites s ON s.id = x.site_id"
)


@mutation
def run_charges(
    db: Database,
    actor: str,
    code: str,
    site_code: str,
    period_start: str,
    period_end: str,
    surcharge_bps: int = 0,
    tax_bps: int = 0,
) -> Row:
    code = v.require_code(code, "charge run code")
    site = get_site(db, site_code)
    if site["status"] == "closed":
        raise StateError(f"clinic site {site_code} is closed; it takes no charge runs")
    start, end = v.parse_period(period_start, period_end)
    surcharge_rate = require_bps(surcharge_bps, "surcharge basis points")
    tax_rate = require_bps(tax_bps, "tax basis points")
    overlap = db.query_one(
        "SELECT code FROM clinic_charge_runs"
        " WHERE site_id = ? AND status <> 'void'"
        " AND period_start <= ? AND period_end >= ?",
        (site["id"], end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"charge run {overlap['code']} already covers site {site_code}"
            " in that period; void it before re-running"
        )
    grouped = db.query(
        "SELECT p.id AS programme_id, p.code AS programme_code,"
        " p.per_piece_cents, p.exchange_fee_cents, p.decon_fee_cents,"
        " p.minimum_cents, COUNT(e.id) AS exchange_count,"
        " SUM(e.delivered_qty) AS piece_qty, SUM(e.flagged_qty) AS flagged_qty"
        " FROM clinic_exchanges e"
        " JOIN clinic_programmes p ON p.id = e.programme_id"
        " WHERE p.site_id = ? AND e.status = 'reconciled'"
        "   AND e.charge_run_id IS NULL"
        "   AND substr(e.occurred_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY p.id ORDER BY p.code",
        (site["id"], start.isoformat(), end.isoformat()),
    )
    if not grouped:
        raise ConflictError(
            f"no reconciled unclaimed exchanges for site {site_code}"
            f" between {start.isoformat()} and {end.isoformat()}"
        )
    lines: list[_ChargeLine] = []
    for row in grouped:
        computed = (
            int(row["piece_qty"]) * int(row["per_piece_cents"])
            + int(row["exchange_count"]) * int(row["exchange_fee_cents"])
            + int(row["flagged_qty"]) * int(row["decon_fee_cents"])
        )
        minimum_applied = 1 if computed < int(row["minimum_cents"]) else 0
        lines.append(
            {
                "programme_id": int(row["programme_id"]),
                "programme_code": str(row["programme_code"]),
                "exchange_count": int(row["exchange_count"]),
                "piece_qty": int(row["piece_qty"]),
                "flagged_qty": int(row["flagged_qty"]),
                "base_cents": max(computed, int(row["minimum_cents"])),
                "minimum_applied": minimum_applied,
                "surcharge_cents": 0,
                "tax_cents": 0,
                "total_cents": 0,
            }
        )
    base_total = sum(line["base_cents"] for line in lines)
    surcharge_total = bps_share(base_total, surcharge_rate)
    surcharges = allocate_exact(
        surcharge_total,
        [(line["programme_code"], line["base_cents"]) for line in lines],
    )
    for line in lines:
        line["surcharge_cents"] = surcharges[line["programme_code"]]
    tax_total = bps_share(base_total + surcharge_total, tax_rate)
    taxes = allocate_exact(
        tax_total,
        [
            (
                line["programme_code"],
                line["base_cents"] + line["surcharge_cents"],
            )
            for line in lines
        ],
    )
    for line in lines:
        line["tax_cents"] = taxes[line["programme_code"]]
        line["total_cents"] = line["base_cents"] + line["surcharge_cents"] + line["tax_cents"]
    run_id = create_coded(
        db,
        actor,
        "clinic_charge_runs",
        "clinic_charge_run",
        "clinic charge run",
        {
            "code": code,
            "site_id": site["id"],
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "exchange_count": sum(line["exchange_count"] for line in lines),
            "piece_qty": sum(line["piece_qty"] for line in lines),
            "flagged_qty": sum(line["flagged_qty"] for line in lines),
            "base_cents": base_total,
            "surcharge_bps": surcharge_rate,
            "surcharge_cents": surcharge_total,
            "tax_bps": tax_rate,
            "tax_cents": tax_total,
            "total_cents": base_total + surcharge_total + tax_total,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "site": site_code, "total_cents": base_total + surcharge_total + tax_total},
    )
    for line in lines:
        insert_child_row(
            db,
            "clinic_charge_lines",
            {
                "run_id": run_id,
                "programme_id": line["programme_id"],
                "exchange_count": line["exchange_count"],
                "piece_qty": line["piece_qty"],
                "flagged_qty": line["flagged_qty"],
                "base_cents": line["base_cents"],
                "minimum_applied": line["minimum_applied"],
                "surcharge_cents": line["surcharge_cents"],
                "tax_cents": line["tax_cents"],
                "total_cents": line["total_cents"],
            },
        )
    db.execute(
        "UPDATE clinic_exchanges SET charge_run_id = ?"
        " WHERE status = 'reconciled' AND charge_run_id IS NULL"
        "   AND substr(occurred_at, 1, 10) BETWEEN ? AND ?"
        "   AND programme_id IN (SELECT id FROM clinic_programmes WHERE site_id = ?)",
        (run_id, start.isoformat(), end.isoformat(), site["id"]),
    )
    return get_charge_run(db, code)


def get_charge_run(db: Database, code: str) -> Row:
    run = fetch_coded_row(db, _CHARGE_SELECT, code, "clinic charge run")
    run["lines"] = db.query(
        "SELECT p.code AS programme_code, l.exchange_count, l.piece_qty,"
        " l.flagged_qty, l.base_cents, l.minimum_applied, l.surcharge_cents,"
        " l.tax_cents, l.total_cents"
        " FROM clinic_charge_lines l"
        " JOIN clinic_programmes p ON p.id = l.programme_id"
        " WHERE l.run_id = ? ORDER BY p.code",
        (run["id"],),
    )
    return run


def list_charge_runs(
    db: Database, site_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHARGE_STATUSES)
    site = v.require_code(site_code, "site code") if site_code else None
    return list_select(
        db, _CHARGE_SELECT, "x.period_start, x.code", limit, ("s.code", site), ("x.status", cleaned)
    )


@mutation
def approve_charge(db: Database, actor: str, code: str, on: str) -> Row:
    run = get_charge_run(db, code)
    day = v.parse_date(on, "approved date")
    if day.isoformat() < str(run["period_end"]):
        raise ConflictError("a charge run cannot be approved before its period ends")
    require_second_person(actor, str(run["created_by"]), "charge approval")
    move_status(
        db,
        actor,
        "clinic_charge_runs",
        "clinic_charge_run",
        "clinic charge run",
        run,
        "approved",
        _CHARGE_TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day.isoformat()},
    )
    return get_charge_run(db, code)


@mutation
def settle_charge(db: Database, actor: str, code: str, on: str, settlement_ref: str) -> Row:
    run = get_charge_run(db, code)
    day = v.parse_date(on, "settled date")
    if str(run["approved_on"]) and day.isoformat() < str(run["approved_on"]):
        raise ConflictError("a charge run cannot settle before it was approved")
    require_second_person(actor, str(run["approved_by"]), "charge settlement")
    require_second_person(actor, str(run["created_by"]), "charge settlement")
    move_status(
        db,
        actor,
        "clinic_charge_runs",
        "clinic_charge_run",
        "clinic charge run",
        run,
        "settled",
        _CHARGE_TRANSITIONS,
        extra={
            "settled_by": actor,
            "settled_on": day.isoformat(),
            "settlement_ref": v.require_code(settlement_ref, "settlement reference"),
        },
    )
    return get_charge_run(db, code)


@mutation
def void_charge(db: Database, actor: str, code: str, reason: str) -> Row:
    run = get_charge_run(db, code)
    if run["status"] == "approved":
        require_second_person(actor, str(run["approved_by"]), "charge void")
    move_status(
        db,
        actor,
        "clinic_charge_runs",
        "clinic_charge_run",
        "clinic charge run",
        run,
        "void",
        _CHARGE_TRANSITIONS,
        extra={"void_reason": v.require_text(reason, "void reason", 500)},
    )
    db.execute(
        "UPDATE clinic_exchanges SET charge_run_id = NULL WHERE charge_run_id = ?",
        (run["id"],),
    )
    audit_row(
        db,
        actor,
        "clinic_charge_run.released",
        "clinic_charge_run",
        int(run["id"]),
        {"code": code, "exchanges_released": run["exchange_count"]},
    )
    return get_charge_run(db, code)
