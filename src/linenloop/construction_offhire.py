"""Off-hire inspections, damage/loss charges and hire settlement.

Checkout and off-hire are inspections, not status flips: each names
an inspector and a condition, and the off-hire inspection prices
the contract -- chargeable days inclusive of both ends at the
snapshotted daily rate, plus damage and loss charges that must
agree with the condition found. A damaged item goes to maintenance
and a lost one retires; neither quietly returns to the available
pool. Settlement splits the total against the deposit exactly --
applied, balance due and refund always reconcile -- and the
settler may be neither the contract's creator nor its off-hire
inspector.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.construction_common import (
    audit_row,
    create_row,
    list_rows,
    require_cents,
    require_segregated,
    stamp,
)
from linenloop.construction_hire import get_hire_contract
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError

CONDITIONS = ("good", "worn", "damaged", "lost")

_SELECT = (
    "SELECT x.*, c.code AS contract_code FROM construction_hire_inspections x"
    " JOIN construction_hire_contracts c ON c.id = x.contract_id"
)


def _check_condition(condition: str, damage: int, loss: int, kind: str) -> None:
    if kind == "checkout" and (damage or loss or condition == "lost"):
        raise ValidationError("a checkout inspection carries no damage or loss charge")
    if condition == "good" and (damage or loss):
        raise ValidationError("condition good carries no damage or loss charge")
    if condition == "worn" and loss:
        raise ValidationError("condition worn carries no loss charge")
    if condition == "damaged" and damage <= 0:
        raise ValidationError("condition damaged needs a positive damage charge")
    if condition == "lost" and loss <= 0:
        raise ValidationError("condition lost needs a positive loss charge")


@mutation
def inspect_hire(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    kind: str,
    condition: str,
    inspected_on: str,
    inspector: str,
    *,
    damage_cents: int = 0,
    loss_cents: int = 0,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "hire inspection code")
    kind = v.require_choice(kind, ("checkout", "offhire"), "inspection kind")
    condition = v.require_choice(condition, CONDITIONS, "hire condition")
    day = v.parse_date(inspected_on, "inspection date")
    damage = require_cents(damage_cents, "damage cents")
    loss = require_cents(loss_cents, "loss cents")
    _check_condition(condition, damage, loss, kind)
    contract = get_hire_contract(db, contract_code)
    expected = "reserved" if kind == "checkout" else "on_hire"
    if str(contract["status"]) != expected:
        raise StateError(
            f"hire contract {contract_code} is {contract['status']};"
            f" a {kind} inspection needs a {expected} contract"
        )
    if day < date.fromisoformat(str(contract["starts_on"])):
        raise ValidationError("inspection date must not be before the hire start date")
    create_row(
        db,
        actor,
        "construction_hire_inspections",
        "construction_hire_inspection",
        "hire inspection",
        {
            "code": code,
            "contract_id": int(contract["id"]),
            "kind": kind,
            "condition": condition,
            "damage_cents": damage,
            "loss_cents": loss,
            "inspected_on": day.isoformat(),
            "inspector": v.require_text(inspector, "inspector", 100),
            "notes": v.optional_text(notes, "inspection notes"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    if kind == "checkout":
        db.execute(
            "UPDATE construction_hire_contracts SET status = 'on_hire' WHERE id = ?",
            (contract["id"],),
        )
        db.execute(
            "UPDATE construction_hire_items SET status = 'on_hire' WHERE id = ?",
            (contract["hire_item_id"],),
        )
    else:
        starts = date.fromisoformat(str(contract["starts_on"]))
        hire_days = (day - starts).days + 1
        hire_cents = hire_days * int(contract["daily_rate_cents"])
        db.execute(
            "UPDATE construction_hire_contracts SET status = 'returned',"
            " returned_on = ?, hire_days = ?, hire_cents = ?, damage_cents = ?,"
            " loss_cents = ?, total_cents = ? WHERE id = ?",
            (
                day.isoformat(),
                hire_days,
                hire_cents,
                damage,
                loss,
                hire_cents + damage + loss,
                contract["id"],
            ),
        )
        item_status = (
            "retired" if condition == "lost" else "maintenance" if damage > 0 else "available"
        )
        db.execute(
            "UPDATE construction_hire_items SET status = ? WHERE id = ?",
            (item_status, contract["hire_item_id"]),
        )
    audit_row(
        db,
        actor,
        f"construction_hire_contract.{kind}",
        "construction_hire_contract",
        int(contract["id"]),
        {
            "code": contract_code,
            "inspection": code,
            "condition": condition,
            "damage_cents": damage,
            "loss_cents": loss,
        },
    )
    return get_hire_contract(db, contract_code)


def list_inspections(db: Database, contract_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(db, _SELECT, "x.id", limit, ("c.code", contract_code or None))


@mutation
def settle_hire(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "settlement date")
    contract = get_hire_contract(db, code)
    if str(contract["status"]) != "returned":
        raise StateError(
            f"hire contract {code} is {contract['status']}; settlement needs a returned contract"
        )
    inspection = db.query_one(
        "SELECT inspector FROM construction_hire_inspections"
        " WHERE contract_id = ? AND kind = 'offhire'",
        (contract["id"],),
    )
    require_segregated(
        actor,
        str(contract["created_by"]),
        str(inspection["inspector"]) if inspection else "",
        what="settle",
    )
    total = int(contract["total_cents"])
    deposit = int(contract["deposit_cents"])
    applied = min(deposit, total)
    db.execute(
        "UPDATE construction_hire_contracts SET status = 'settled',"
        " deposit_applied_cents = ?, balance_due_cents = ?,"
        " deposit_refund_cents = ?, settled_by = ?, settled_on = ? WHERE id = ?",
        (applied, total - applied, deposit - applied, actor, day.isoformat(), contract["id"]),
    )
    audit_row(
        db,
        actor,
        "construction_hire_contract.settle",
        "construction_hire_contract",
        int(contract["id"]),
        {
            "code": code,
            "total_cents": total,
            "deposit_applied_cents": applied,
            "balance_due_cents": total - applied,
            "deposit_refund_cents": deposit - applied,
        },
    )
    return get_hire_contract(db, code)


def hire_report(db: Database, period_start: str, period_end: str) -> Row:
    """Hire volume and charges for contracts starting in a period."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS contracts,"
        " COALESCE(SUM(hire_cents), 0) AS hire_cents,"
        " COALESCE(SUM(damage_cents), 0) AS damage_cents,"
        " COALESCE(SUM(loss_cents), 0) AS loss_cents,"
        " COALESCE(SUM(total_cents), 0) AS total_cents,"
        " COALESCE(SUM(balance_due_cents), 0) AS balance_due_cents,"
        " COALESCE(SUM(deposit_refund_cents), 0) AS deposit_refund_cents,"
        " SUM(CASE WHEN status = 'on_hire' AND due_on < ? THEN 1 ELSE 0 END)"
        "  AS overdue_on_hire,"
        " SUM(CASE WHEN status = 'returned' THEN 1 ELSE 0 END) AS awaiting_settlement"
        " FROM construction_hire_contracts"
        " WHERE starts_on >= ? AND starts_on <= ?",
        (end.isoformat(), start.isoformat(), end.isoformat()),
    )
    result: Row = dict(row) if row else {}
    for key in list(result):
        result[key] = int(result[key] or 0)
    return {"period_start": start.isoformat(), "period_end": end.isoformat(), **result}
