"""Guardrailed price experiments on rate cards.

This builds on the generic A/B framework in
:mod:`linenloop.experiments` -- deterministic assignment, observations
that derive their variant, decision statistics -- and adds only what
pricing needs and a generic test must not carry: a control and a
treatment rate card, a unit cost, a margin floor every treatment price
must clear before the test may start, a cap on the discount the
treatment card implies against control, and a breach limit that stops
the test when observed margin falls through the floor. Observations
are money (revenue, cost, pieces per contract) and also feed the
underlying experiment as margin-bps values, so the statistics and the
commercial guardrails read the same events.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.experiments import (
    assign_subject,
    create_experiment,
    record_observation,
    set_experiment_status,
)
from linenloop.items import get_item
from linenloop.rate_cards import get_card, list_card_lines
from linenloop.records import check_transition, insert_coded, list_coded_by_status
from linenloop.tenders_common import discount_bps, fetch_coded, margin_bps, new_coded

STATUSES = ("draft", "running", "stopped", "decided")
DECISIONS = ("adopt", "reject", "extend")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("running",),
    "running": ("stopped", "decided"),
    "stopped": ("decided",),
    "decided": (),
}
_SELECT = (
    "SELECT p.*, e.code AS experiment_code, cc.code AS control_card_code,"
    " tc.code AS treatment_card_code, i.code AS item_code FROM price_experiments p"
    " JOIN experiments e ON e.id = p.experiment_id"
    " JOIN rate_cards cc ON cc.id = p.control_card_id"
    " JOIN rate_cards tc ON tc.id = p.treatment_card_id"
    " LEFT JOIN items i ON i.id = p.item_id WHERE p.code = ?"
)


def _card_prices(db: Database, card_code: str, item_code: str | None) -> dict[tuple[str, int], int]:
    return {
        (str(line["item_code"]), int(line["min_quantity"])): int(line["rental_cents"])
        for line in list_card_lines(db, card_code)
        if item_code is None or line["item_code"] == item_code
    }


def guardrail_check(
    db: Database,
    control_card_code: str,
    treatment_card_code: str,
    unit_cost_cents: int,
    margin_floor_bps: int,
    max_discount_bps: int,
    item_code: str | None = None,
) -> Row:
    """Check treatment prices against the margin floor and discount cap."""
    v.require_int(unit_cost_cents, "unit cost", minimum=0)
    v.require_int(margin_floor_bps, "margin floor basis points", -10000, 9999)
    v.require_int(max_discount_bps, "maximum discount basis points", 0, 10000)
    control = _card_prices(db, control_card_code, item_code)
    treatment = _card_prices(db, treatment_card_code, item_code)
    if not treatment:
        raise StateError(f"treatment card {treatment_card_code} prices nothing in scope")
    breaches, discounts = [], []
    for key in sorted(treatment):
        price = treatment[key]
        margin = margin_bps(price, unit_cost_cents) if price > 0 else -10000
        if margin < margin_floor_bps:
            breaches.append(
                {
                    "item_code": key[0],
                    "min_quantity": key[1],
                    "price_cents": price,
                    "margin_bps": margin,
                }
            )
        if key in control and control[key] > 0:
            discounts.append(discount_bps(control[key], price))
    worst_discount = max(discounts) if discounts else 0
    return {
        "treatment_lines": len(treatment),
        "margin_breaches": breaches,
        "worst_discount_bps": worst_discount,
        "discount_within_cap": worst_discount <= max_discount_bps,
        "passes": not breaches and worst_discount <= max_discount_bps,
    }


@mutation
def create_price_experiment(
    db: Database,
    actor: str,
    code: str,
    control_card_code: str,
    treatment_card_code: str,
    unit_cost_cents: int,
    margin_floor_bps: int = 1500,
    max_discount_bps: int = 1000,
    item_code: str | None = None,
    min_observations_per_arm: int = 5,
    max_guardrail_breaches: int = 1,
    max_revenue_drop_bps: int = 500,
    allocation_bps: int = 5000,
) -> Row:
    """Register a price test; guardrails must pass before it exists."""
    code = new_coded(db, "price_experiments", code, "price experiment", "price experiment code")
    if control_card_code == treatment_card_code:
        raise ValidationError("control and treatment cards must differ")
    control, treatment = get_card(db, control_card_code), get_card(db, treatment_card_code)
    for card, label in ((control, "control"), (treatment, "treatment")):
        if card["status"] != "active":
            raise StateError(f"{label} card {card['code']} is {card['status']}; activate it first")
    v.require_int(min_observations_per_arm, "minimum observations per arm", 1, 100000)
    v.require_int(max_guardrail_breaches, "maximum guardrail breaches", 1, 1000)
    v.require_int(max_revenue_drop_bps, "maximum revenue drop basis points", 0, 10000)
    check = guardrail_check(
        db,
        control_card_code,
        treatment_card_code,
        unit_cost_cents,
        margin_floor_bps,
        max_discount_bps,
        item_code,
    )
    if check["margin_breaches"]:
        first = check["margin_breaches"][0]
        raise StateError(
            f"treatment price {first['price_cents']} for {first['item_code']} margins"
            f" {first['margin_bps']} bps, below the {margin_floor_bps} bps floor"
        )
    if not check["discount_within_cap"]:
        raise StateError(
            f"treatment discount {check['worst_discount_bps']} bps exceeds the"
            f" {max_discount_bps} bps cap"
        )
    experiment = create_experiment(
        db,
        actor,
        f"PX-{code}",
        f"Price test {code}",
        "continuous",
        "margin_bps",
        hypothesis=f"{treatment_card_code} vs {control_card_code} at floor {margin_floor_bps}",
        allocation_bps=allocation_bps,
    )
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    insert_coded(
        db,
        actor,
        "price_experiments",
        "price_experiment",
        {
            "code": code,
            "experiment_id": experiment["id"],
            "control_card_id": control["id"],
            "treatment_card_id": treatment["id"],
            "item_id": item_id,
            "unit_cost_cents": unit_cost_cents,
            "margin_floor_bps": margin_floor_bps,
            "max_discount_bps": max_discount_bps,
            "min_observations_per_arm": min_observations_per_arm,
            "max_guardrail_breaches": max_guardrail_breaches,
            "max_revenue_drop_bps": max_revenue_drop_bps,
            "actor": actor,
            "created_at": utc_now(),
        },
        {"code": code, "worst_discount_bps": check["worst_discount_bps"]},
    )
    return get_price_experiment(db, code)


def get_price_experiment(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "price experiment", "price experiment code")


def list_price_experiments(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    return list_coded_by_status(db, "price_experiments", STATUSES, status, limit)


@mutation
def set_price_experiment_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Start or stop, keeping the underlying experiment in step."""
    status = v.require_choice(status, STATUSES, "status")
    test = get_price_experiment(db, code)
    check_transition(str(test["status"]), status, _TRANSITIONS, "price experiment", code)
    if status == "decided":
        raise StateError("use decide_price_experiment so guardrails gate the decision")
    if status == "running":
        check = guardrail_check(
            db,
            str(test["control_card_code"]),
            str(test["treatment_card_code"]),
            int(test["unit_cost_cents"]),
            int(test["margin_floor_bps"]),
            int(test["max_discount_bps"]),
            test["item_code"],
        )
        if not check["passes"]:
            raise StateError(f"price experiment {code} no longer passes its guardrails")
    set_experiment_status(
        db, actor, str(test["experiment_code"]), "running" if status == "running" else "stopped"
    )
    stamp = "started_at" if status == "running" else "ended_at"
    db.execute(
        f"UPDATE price_experiments SET status = ?, {stamp} = ? WHERE id = ?",  # noqa: S608
        (status, utc_now(), test["id"]),
    )
    db.audit(
        actor,
        "price_experiment.status",
        "price_experiment",
        int(test["id"]),
        {"code": code, "to": status},
    )
    return get_price_experiment(db, code)


@mutation
def assign_contract(db: Database, actor: str, code: str, contract_code: str) -> Row:
    """Assign a contract to its deterministic arm (control/treatment)."""
    test = get_price_experiment(db, code)
    if test["status"] != "running":
        raise StateError(f"price experiment {code} is {test['status']}; assignments need running")
    contract = get_contract(db, contract_code)
    if contract["status"] != "active":
        raise StateError(f"contract {contract_code} is {contract['status']}; assign active ones")
    assignment = assign_subject(db, actor, str(test["experiment_code"]), contract_code)
    card = (
        test["treatment_card_code"]
        if assignment["variant"] == "treatment"
        else test["control_card_code"]
    )
    return {
        "price_experiment_code": code,
        "contract_code": contract_code,
        "variant": assignment["variant"],
        "rate_card_code": card,
        "already_assigned": assignment["already_assigned"],
    }


@mutation
def record_price_observation(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    revenue_cents: int,
    cost_cents: int,
    pieces: int,
    observed_on: str | None = None,
) -> Row:
    """Record money for an assigned contract; breaches can stop the test."""
    test = get_price_experiment(db, code)
    if test["status"] != "running":
        raise StateError(f"price experiment {code} is {test['status']}; observations need running")
    v.require_int(cost_cents, "cost cents", minimum=0)
    v.require_int(pieces, "pieces", 1, 10**9)
    margin = margin_bps(revenue_cents, cost_cents)
    day = v.parse_date(observed_on, "observed date") if observed_on else date.today()
    # The generic registry derives the variant and refuses unassigned
    # subjects; margin bps is the continuous primary metric.
    observation = record_observation(
        db, actor, str(test["experiment_code"]), contract_code, float(margin), day.isoformat()
    )
    contract = get_contract(db, contract_code)
    breach = 1 if margin < int(test["margin_floor_bps"]) else 0
    db.execute(
        "INSERT INTO price_experiment_observations (price_experiment_id, contract_id, variant,"
        " revenue_cents, cost_cents, pieces, margin_bps, breach, observed_on, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            test["id"],
            contract["id"],
            observation["variant"],
            revenue_cents,
            cost_cents,
            pieces,
            margin,
            breach,
            day.isoformat(),
            actor,
            utc_now(),
        ),
    )
    breaches = breach_count(db, int(test["id"]))
    stopped = breach and breaches >= int(test["max_guardrail_breaches"])
    if stopped:
        set_experiment_status(db, actor, str(test["experiment_code"]), "stopped")
        db.execute(
            "UPDATE price_experiments SET status = 'stopped', ended_at = ? WHERE id = ?",
            (utc_now(), test["id"]),
        )
    db.audit(
        actor,
        "price_experiment.observe",
        "price_experiment",
        int(test["id"]),
        {
            "code": code,
            "contract": contract_code,
            "margin_bps": margin,
            "breach": bool(breach),
            "auto_stopped": bool(stopped),
        },
    )
    return {
        "price_experiment_code": code,
        "contract_code": contract_code,
        "variant": observation["variant"],
        "margin_bps": margin,
        "breach": bool(breach),
        "breaches": breaches,
        "auto_stopped": bool(stopped),
        "revenue_per_piece_cents": round(revenue_cents / pieces, 2),
    }


def breach_count(db: Database, test_id: int) -> int:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM price_experiment_observations"
        " WHERE price_experiment_id = ? AND breach = 1",
        (test_id,),
    )
    return int(row["n"]) if row else 0
