"""Charge runs: a period's stay money, gathered exactly once.

Building a run for a property and period collects the lines an
operator would otherwise assemble by hand: completed
changeovers at their quoted (peak-inclusive) charge, approved
damage claims decided in the period, term contracts prorated
by overlapping days over seven, and an optional shared pool --
the communal laundry bill, the hall's towel service -- split
over active units by sleeps with largest-remainder
apportionment so the shares sum to the pool to the cent. A
second live run overlapping the same property period is
refused, because double-charging a guest is worse than making
an operator void and rebuild. Posting is a second-person act
dated at or after the period end; voiding a posted run is too,
and needs a reason, so money that was billed never quietly
un-bills itself.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)
from linenloop.stay_common import apportion_cents, insert_child_row, require_cents
from linenloop.stay_properties import get_property
from linenloop.stay_terms import term_charge_for_period

CHARGE_RUN_STATUSES = ("draft", "posted", "void")
SOURCE_KINDS = ("changeover", "damage_claim", "term_contract", "shared_pool")
_RUN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("posted", "void"),
    "posted": ("void",),
    "void": (),
}
_RUN_SELECT = (
    "SELECT x.*, p.code AS property_code FROM stay_charge_runs x"
    " JOIN stay_properties p ON p.id = x.property_id"
)


def _period_lines(db: Database, property_id: int, start: date, end: date) -> list[Row]:
    """Charge lines the period's own activity earns, in source order."""
    lines: list[Row] = []
    changeovers = db.query(
        "SELECT c.code, c.unit_id, c.kind, c.completed_on, c.quoted_charge_cents"
        " FROM stay_changeovers c JOIN stay_units u ON u.id = c.unit_id"
        " WHERE u.property_id = ? AND c.status = 'completed'"
        " AND c.completed_on >= ? AND c.completed_on <= ? ORDER BY c.code",
        (property_id, start.isoformat(), end.isoformat()),
    )
    for row in changeovers:
        lines.append(
            {
                "unit_id": int(row["unit_id"]),
                "source_kind": "changeover",
                "source_code": str(row["code"]),
                "description": f"{row['kind']} changeover completed {row['completed_on']}",
                "amount_cents": int(row["quoted_charge_cents"]),
            }
        )
    claims = db.query(
        "SELECT c.code, c.unit_id, c.description, c.total_cents"
        " FROM stay_damage_claims c JOIN stay_units u ON u.id = c.unit_id"
        " WHERE u.property_id = ? AND c.status = 'approved'"
        " AND c.decided_on >= ? AND c.decided_on <= ? ORDER BY c.code",
        (property_id, start.isoformat(), end.isoformat()),
    )
    for row in claims:
        lines.append(
            {
                "unit_id": int(row["unit_id"]),
                "source_kind": "damage_claim",
                "source_code": str(row["code"]),
                "description": str(row["description"]),
                "amount_cents": int(row["total_cents"]),
            }
        )
    terms = db.query(
        "SELECT t.* FROM stay_term_contracts t JOIN stay_units u ON u.id = t.unit_id"
        " WHERE u.property_id = ? AND t.status IN ('active', 'completed', 'terminated')"
        " AND t.starts_on <= ? AND ? <= t.ends_on ORDER BY t.code",
        (property_id, end.isoformat(), start.isoformat()),
    )
    for term in terms:
        amount = term_charge_for_period(term, start, end)
        if amount <= 0:
            continue
        lines.append(
            {
                "unit_id": int(term["unit_id"]),
                "source_kind": "term_contract",
                "source_code": str(term["code"]),
                "description": (f"term linen charge {start.isoformat()} to {end.isoformat()}"),
                "amount_cents": amount,
            }
        )
    return lines


def _shared_lines(
    db: Database, property_id: int, pool_cents: int, start: date, end: date
) -> list[Row]:
    """A shared pool split over active units by sleeps, exactly."""
    if pool_cents == 0:
        return []
    units = db.query(
        "SELECT id, code, sleeps FROM stay_units"
        " WHERE property_id = ? AND status = 'active' ORDER BY code",
        (property_id,),
    )
    if not units:
        raise StateError("a shared pool needs at least one active unit to split over")
    shares = apportion_cents(pool_cents, [int(unit["sleeps"]) for unit in units])
    return [
        {
            "unit_id": int(unit["id"]),
            "source_kind": "shared_pool",
            "source_code": f"shared:{unit['code']}",
            "description": (
                f"shared pool share {start.isoformat()} to {end.isoformat()}"
                f" (sleeps {unit['sleeps']})"
            ),
            "amount_cents": share,
        }
        for unit, share in zip(units, shares, strict=True)
    ]


@mutation
def build_charge_run(
    db: Database,
    actor: str,
    code: str,
    property_code: str,
    period_start: str,
    period_end: str,
    shared_pool_cents: int = 0,
) -> Row:
    """Build a draft run whose lines sum to its total exactly."""
    prop = get_property(db, property_code)
    start, end = v.parse_period(period_start, period_end)
    if (end - start).days > 366:
        raise ValidationError("a charge period spans at most 367 days")
    pool = require_cents(shared_pool_cents, "shared pool cents", 0)
    clash = db.query_one(
        "SELECT code FROM stay_charge_runs WHERE property_id = ?"
        " AND status IN ('draft', 'posted')"
        " AND period_start <= ? AND ? <= period_end ORDER BY code LIMIT 1",
        (prop["id"], end.isoformat(), start.isoformat()),
    )
    if clash is not None:
        raise StateError(
            f"property {property_code} already has live charge run {clash['code']}"
            " overlapping that period; void it before rebuilding"
        )
    lines = _period_lines(db, int(prop["id"]), start, end)
    lines.extend(_shared_lines(db, int(prop["id"]), pool, start, end))
    if not lines:
        raise StateError(
            f"nothing to charge property {property_code} for"
            f" {start.isoformat()} to {end.isoformat()}: no completed"
            " changeovers, approved claims, term overlap or shared pool"
        )
    total = sum(int(line["amount_cents"]) for line in lines)
    code = v.require_code(code, "charge run code")
    run_id = create_coded(
        db,
        actor,
        "stay_charge_runs",
        "stay_charge_run",
        "charge run",
        {
            "code": code,
            "property_id": int(prop["id"]),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "shared_pool_cents": pool,
            "total_cents": total,
            "line_count": len(lines),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "total_cents": total, "lines": len(lines)},
    )
    for line in lines:
        insert_child_row(db, "stay_charge_lines", {"run_id": run_id, **line})
    return charge_run_detail(db, code)


def get_charge_run(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _RUN_SELECT, code, "charge run")


def charge_run_detail(db: Database, code: str) -> Row:
    """One run with its lines and per-source subtotals."""
    run = get_charge_run(db, code)
    lines = db.query(
        "SELECT l.source_kind, l.source_code, l.description, l.amount_cents,"
        " u.code AS unit_code FROM stay_charge_lines l"
        " JOIN stay_units u ON u.id = l.unit_id WHERE l.run_id = ?"
        " ORDER BY l.source_kind, l.source_code, u.code",
        (run["id"],),
    )
    subtotals = {
        kind: sum(int(line["amount_cents"]) for line in lines if line["source_kind"] == kind)
        for kind in SOURCE_KINDS
    }
    return {**run, "lines": lines, "subtotals_cents": subtotals}


def list_charge_runs(
    db: Database,
    property_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHARGE_RUN_STATUSES)
    return list_select(
        db,
        _RUN_SELECT,
        "x.period_start, x.code",
        limit,
        ("p.code", property_code or None),
        ("x.status", cleaned),
    )


@mutation
def move_charge_run(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str = "",
    reason: str = "",
) -> Row:
    """Post a run (second person) or void it with a reason."""
    run = get_charge_run(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "posted":
        require_second_person(actor, str(run["created_by"]), f"posting charge run {code}")
        if not on:
            raise ValidationError("posting a charge run needs an --on date")
        day = v.parse_date(on, "posted on")
        if day.isoformat() < str(run["period_end"]):
            raise ValidationError(
                "a charge run posts at or after its period end"
                f" {run['period_end']}, not {day.isoformat()}"
            )
        extra = {"posted_by": actor, "posted_on": day.isoformat()}
    elif target == "void":
        if not reason.strip():
            raise ValidationError("voiding a charge run needs a --reason")
        if run["status"] == "posted":
            require_second_person(actor, str(run["posted_by"]), f"voiding charge run {code}")
            require_second_person(actor, str(run["created_by"]), f"voiding charge run {code}")
        extra = {"void_reason": v.require_text(reason, "void reason", 500)}
    move_status(
        db,
        actor,
        "stay_charge_runs",
        "stay_charge_run",
        "charge run",
        run,
        status,
        _RUN_TRANSITIONS,
        extra=extra,
    )
    if target == "void":
        audit_row(
            db,
            actor,
            "stay_charge_run.void",
            "stay_charge_run",
            int(run["id"]),
            {"code": code, "reason": extra["void_reason"]},
        )
    return charge_run_detail(db, code)
