"""Chemical dosing: what each wash program consumes per kilogram.

A dosing rule is quantity-per-kg of dry load with a floor for small
loads (a half-empty machine still needs its minimum chemistry). Dosing
a batch issues the consumables from the batch plant's store at FIFO
cost, so chemical cost per kilogram washed is a measured number, and a
batch that cannot be dosed because the store is empty fails before the
wash starts rather than halfway through it.
"""

from __future__ import annotations

import math

from linenloop import validation as v
from linenloop.consumables import balance, get_consumable, issue_consumable
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.items import WASH_PROGRAMS
from linenloop.laundry import get_batch, list_batch_lines


@mutation
def set_dosing_rule(
    db: Database,
    actor: str,
    program: str,
    consumable_code: str,
    quantity_per_kg: int,
    minimum_quantity: int = 0,
) -> Row:
    program = v.require_choice(program, WASH_PROGRAMS, "wash program")
    consumable = get_consumable(db, consumable_code)
    if consumable["status"] != "active":
        raise StateError(f"consumable {consumable_code} is retired")
    db.execute(
        "INSERT INTO dosing_rules (program, consumable_id, quantity_per_kg,"
        " minimum_quantity, created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (program, consumable_id) DO UPDATE SET"
        " quantity_per_kg = excluded.quantity_per_kg,"
        " minimum_quantity = excluded.minimum_quantity",
        (
            program,
            consumable["id"],
            v.require_int(quantity_per_kg, "quantity per kg", 0, 1000000),
            v.require_int(minimum_quantity, "minimum quantity", 0, 1000000000),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "dosing.rule_set",
        "dosing_rule",
        int(consumable["id"]),
        {"program": program, "consumable": consumable_code},
    )
    return _rule_row(db, program, consumable_code)


def _rule_row(db: Database, program: str, consumable_code: str) -> Row:
    row = db.query_one(
        "SELECT r.*, c.code AS consumable_code, c.unit FROM dosing_rules r"
        " JOIN consumables c ON c.id = r.consumable_id"
        " WHERE r.program = ? AND c.code = ?",
        (program, consumable_code),
    )
    if row is None:  # pragma: no cover - just written in this transaction
        raise NotFoundError(f"no dosing rule for {program}/{consumable_code}")
    return row


def dosing_rules(db: Database, program: str | None = None) -> list[Row]:
    if program is not None:
        program = v.require_choice(program, WASH_PROGRAMS, "wash program")
    return db.query(
        "SELECT r.*, c.code AS consumable_code, c.name AS consumable_name, c.unit"
        " FROM dosing_rules r JOIN consumables c ON c.id = r.consumable_id"
        " WHERE (? IS NULL OR r.program = ?) ORDER BY r.program, c.code",
        (program, program),
    )


def dose_quantity(rule: Row, load_grams: int) -> int:
    """Base units to dose for a load: per-kg rate, floored, rounded up.

    Rounding up matters: rounding a disinfectant dose down to save a
    millilitre is how a thermal program stops disinfecting.
    """
    v.require_int(load_grams, "load grams", 0, 100000000)
    by_weight = math.ceil(int(rule["quantity_per_kg"]) * load_grams / 1000)
    return max(by_weight, int(rule["minimum_quantity"]))


def batch_dose_plan(db: Database, batch_code: str) -> list[Row]:
    """What dosing this batch would consume, without issuing anything."""
    batch = get_batch(db, batch_code)
    load_grams = int(batch["load_grams"])
    plan: list[Row] = []
    for rule in dosing_rules(db, str(batch["program"])):
        quantity = dose_quantity(rule, load_grams)
        on_hand = balance(db, str(rule["consumable_code"]), batch["plant_code"])
        plan.append(
            {
                "consumable_code": rule["consumable_code"],
                "unit": rule["unit"],
                "quantity": quantity,
                "on_hand": on_hand,
                "sufficient": on_hand >= quantity,
            }
        )
    return plan


@mutation
def dose_batch(db: Database, actor: str, batch_code: str) -> dict[str, object]:
    """Issue the batch's chemicals; all-or-nothing across consumables."""
    batch = get_batch(db, batch_code)
    if batch["status"] not in ("queued", "washing"):
        raise StateError(
            f"batch {batch_code} is {batch['status']}; dosing happens before or during washing"
        )
    if not list_batch_lines(db, batch_code):
        raise ConflictError(f"batch {batch_code} has no lines; nothing to dose for")
    plan = batch_dose_plan(db, batch_code)
    short = [row for row in plan if not row["sufficient"]]
    if short:
        names = ", ".join(
            f"{row['consumable_code']} needs {row['quantity']} {row['unit']}, has {row['on_hand']}"
            for row in short
        )
        raise ConflictError(f"cannot dose batch {batch_code}: {names}")
    issued: list[Row] = []
    total_cost = 0
    for row in plan:
        if int(row["quantity"]) == 0:
            continue
        result = issue_consumable(
            db,
            actor,
            str(row["consumable_code"]),
            int(row["quantity"]),
            plant_code=batch["plant_code"],
            reason="wash dosing",
            reference=batch_code,
        )
        total_cost += int(result["issue_cost_cents"])
        issued.append({**row, "cost_cents": int(result["issue_cost_cents"])})
    db.audit(
        actor,
        "dosing.batch",
        "wash_batch",
        int(batch["id"]),
        {"code": batch_code, "cost_cents": total_cost},
    )
    load_kg = int(batch["load_grams"]) / 1000
    return {
        "batch_code": batch_code,
        "program": batch["program"],
        "load_grams": int(batch["load_grams"]),
        "issued": issued,
        "total_cost_cents": total_cost,
        "cost_per_kg_cents": round(total_cost / load_kg, 2) if load_kg else None,
    }


def forecast_usage(db: Database) -> list[Row]:
    """Chemical demand implied by queued batches, against stock on hand."""
    queued = db.query(
        "SELECT b.code, b.program, b.plant_id, p.code AS plant_code,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams"
        " FROM wash_batches b LEFT JOIN plants p ON p.id = b.plant_id"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.status = 'queued' GROUP BY b.id"
    )
    demand: dict[str, Row] = {}
    for batch in queued:
        for rule in dosing_rules(db, str(batch["program"])):
            quantity = dose_quantity(rule, int(batch["load_grams"]))
            bucket = demand.setdefault(
                str(rule["consumable_code"]),
                {
                    "consumable_code": rule["consumable_code"],
                    "unit": rule["unit"],
                    "required": 0,
                    "batches": 0,
                },
            )
            bucket["required"] = int(bucket["required"]) + quantity
            bucket["batches"] = int(bucket["batches"]) + 1
    result: list[Row] = []
    for code in sorted(demand):
        bucket = demand[code]
        on_hand = balance(db, code)
        result.append(
            {**bucket, "on_hand": on_hand, "shortfall": max(0, int(bucket["required"]) - on_hand)}
        )
    return result
