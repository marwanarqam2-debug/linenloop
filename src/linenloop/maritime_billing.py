"""Billing splits per voyage, flight and train service.

A billing run gathers the chargeable work closed in a period --
completed turnarounds aggregated to their voyage (or named by
turnaround when the call sailed outside a voyage), closed flight
services, and closed depot cycles aggregated to their sleeper
service -- and splits each service charge among stated payers by
weight. Allocation is largest-remainder per service, so the lines
for one voyage sum to that voyage's charge to the cent and the run
reconciles exactly; share basis points likewise sum to 10000.
Runs may not overlap in period: work billed once cannot be billed
again under a second run covering the same days.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.maritime_common import (
    audit,
    change_status,
    create_row,
    get_row,
    insert_child,
    largest_remainder,
    list_rows,
    parse_splits,
    share_bps_list,
    stamp,
)

_SELECT = "SELECT x.* FROM maritime_billing_runs x"
STATUSES = ("draft", "finalised")
_TRANSITIONS = {"draft": ("finalised",), "finalised": ()}
SERVICE_KINDS = ("voyage", "flight", "train")


def _chargeable_services(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Closed charges in the period, aggregated per billable service."""
    rows = db.query(
        "SELECT 'voyage' AS service_kind,"
        " COALESCE(vo.code, t.code) AS service_code,"
        " SUM(t.charge_cents) AS charge_cents, COUNT(*) AS events"
        " FROM maritime_turnarounds t"
        " JOIN maritime_port_calls c ON c.id = t.port_call_id"
        " LEFT JOIN maritime_voyages vo ON vo.id = c.voyage_id"
        " WHERE t.status = 'completed' AND t.completed_on BETWEEN ? AND ?"
        " GROUP BY service_code"
        " UNION ALL"
        " SELECT 'flight', f.code, f.charge_cents, 1"
        " FROM maritime_flight_services f"
        " WHERE f.status = 'closed' AND f.closed_on BETWEEN ? AND ?"
        " UNION ALL"
        " SELECT 'train', s.code, SUM(cy.charge_cents), COUNT(*)"
        " FROM maritime_depot_cycles cy"
        " JOIN maritime_sleeper_services s ON s.id = cy.service_id"
        " WHERE cy.status = 'closed' AND cy.closed_on BETWEEN ? AND ?"
        " GROUP BY s.code"
        " ORDER BY service_kind, service_code",
        (period_start, period_end, period_start, period_end, period_start, period_end),
    )
    return [row for row in rows if int(row["charge_cents"]) > 0]


@mutation
def run_billing(
    db: Database,
    actor: str,
    code: str,
    period_start: str | None = None,
    period_end: str | None = None,
    splits: str | None = None,
    finalise_on: str | None = None,
) -> Row:
    """Create a billing run for a period, or finalise an existing draft.

    Creation needs the period and the payer splits explicitly;
    finalisation names the run and the date, which must not precede
    the period end -- billing a period before it ends would charge
    for work not yet closed and miss work still to come.
    """
    code = v.require_code(code, "billing run code")
    if finalise_on:
        if period_start or period_end or splits:
            raise ValidationError("finalising a run takes only its code and --finalise-on")
        return _finalise(db, actor, code, finalise_on)
    if not period_start or not period_end or not splits:
        raise ValidationError("a billing run needs --period-start, --period-end and --splits")
    start, end = v.parse_period(period_start, period_end)
    payers = parse_splits(splits)
    overlap = db.query_one(
        "SELECT code FROM maritime_billing_runs"
        " WHERE period_start <= ? AND ? <= period_end ORDER BY period_start LIMIT 1",
        (end.isoformat(), start.isoformat()),
    )
    if overlap:
        raise ConflictError(
            f"billing run {overlap['code']} already covers part of "
            f"{start.isoformat()}..{end.isoformat()}"
        )
    services = _chargeable_services(db, start.isoformat(), end.isoformat())
    if not services:
        raise ConflictError(
            f"no closed voyage, flight or train charges in {start.isoformat()}..{end.isoformat()}"
        )
    weights = [weight for _payer, weight in payers]
    shares = share_bps_list(weights)
    total = sum(int(service["charge_cents"]) for service in services)
    run_id = create_row(
        db,
        actor,
        "maritime_billing_runs",
        "maritime_billing_run",
        "billing run",
        {
            "code": code,
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "total_cents": total,
            "allocated_cents": total,
            "services_count": len(services),
            "payers": ",".join(f"{payer}={weight}" for payer, weight in payers),
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
            "finalised_by": "",
            "finalised_on": "",
        },
        {"code": code, "total_cents": total, "services": len(services)},
    )
    sequence = 0
    for service in services:
        amounts = largest_remainder(int(service["charge_cents"]), weights)
        for (payer, weight), share, amount in zip(payers, shares, amounts, strict=True):
            sequence += 1
            insert_child(
                db,
                "maritime_billing_lines",
                {
                    "code": f"{code}-{sequence:03d}",
                    "run_id": run_id,
                    "service_kind": service["service_kind"],
                    "service_code": service["service_code"],
                    "payer": payer,
                    "weight": weight,
                    "share_bps": share,
                    "amount_cents": amount,
                },
            )
    return billing_detail(db, code)


def _finalise(db: Database, actor: str, code: str, finalise_on: str) -> Row:
    run = get_billing_run(db, code)
    on = v.parse_date(finalise_on, "finalise on")
    if on.isoformat() < str(run["period_end"]):
        raise ValidationError(
            f"finalise date {on.isoformat()} precedes period end {run['period_end']}"
        )
    reconciliation = reconcile_billing(db, code)
    if not reconciliation["reconciled"]:
        raise ConflictError(f"billing run {code} does not reconcile; it cannot finalise")
    change_status(
        db,
        actor,
        "maritime_billing_runs",
        "maritime_billing_run",
        "billing run",
        run,
        code,
        "finalised",
        _TRANSITIONS,
    )
    db.execute(
        "UPDATE maritime_billing_runs SET finalised_by = ?, finalised_on = ? WHERE id = ?",
        (actor, on.isoformat(), run["id"]),
    )
    audit(
        db,
        actor,
        "maritime_billing_run.finalise",
        "maritime_billing_run",
        int(run["id"]),
        {"code": code, "total_cents": run["total_cents"], "finalised_on": on.isoformat()},
    )
    return billing_detail(db, code)


def get_billing_run(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "billing run")


def billing_lines(db: Database, code: str) -> list[Row]:
    run = get_billing_run(db, code)
    return db.query(
        "SELECT code, service_kind, service_code, payer, weight, share_bps,"
        " amount_cents FROM maritime_billing_lines WHERE run_id = ?"
        " ORDER BY service_kind, service_code, payer",
        (run["id"],),
    )


def billing_detail(db: Database, code: str) -> Row:
    run = get_billing_run(db, code)
    lines = billing_lines(db, code)
    run["lines"] = lines
    run["line_count"] = len(lines)
    by_payer: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for line in lines:
        by_payer[str(line["payer"])] = by_payer.get(str(line["payer"]), 0) + int(
            line["amount_cents"]
        )
        by_kind[str(line["service_kind"])] = by_kind.get(str(line["service_kind"]), 0) + int(
            line["amount_cents"]
        )
    run["by_payer_cents"] = by_payer
    run["by_kind_cents"] = by_kind
    run["reconciled"] = reconcile_billing(db, code)["reconciled"]
    run["negative"] = not run["reconciled"]
    return run


def list_billing(
    db: Database,
    code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    if code:
        return billing_detail(db, code)
    cleaned = v.check_listing(limit, status, STATUSES)
    return list_rows(db, _SELECT, "x.period_start, x.code", limit, ("x.status", cleaned))


def reconcile_billing(db: Database, code: str) -> dict[str, object]:
    """Prove a run's lines sum to its total, per service and overall."""
    run = get_billing_run(db, code)
    lines = billing_lines(db, code)
    allocated = sum(int(line["amount_cents"]) for line in lines)
    services = _chargeable_services(db, str(run["period_start"]), str(run["period_end"]))
    expected = {
        (str(s["service_kind"]), str(s["service_code"])): int(s["charge_cents"]) for s in services
    }
    actual: dict[tuple[str, str], int] = {}
    for line in lines:
        key = (str(line["service_kind"]), str(line["service_code"]))
        actual[key] = actual.get(key, 0) + int(line["amount_cents"])
    return {
        "code": code,
        "total_cents": int(run["total_cents"]),
        "allocated_cents": allocated,
        "services_count": int(run["services_count"]),
        "services_match": actual == expected,
        "reconciled": allocated == int(run["total_cents"])
        and allocated == int(run["allocated_cents"])
        and actual == expected,
        "negative": allocated != int(run["total_cents"]) or actual != expected,
    }


__all__ = [
    "SERVICE_KINDS",
    "STATUSES",
    "billing_detail",
    "billing_lines",
    "get_billing_run",
    "list_billing",
    "reconcile_billing",
    "run_billing",
]
