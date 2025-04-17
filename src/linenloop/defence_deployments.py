"""Deployments: snapshotted kit quotes, graded issue and return.

A deployment snapshots required pieces and prices at creation, so
re-pricing cannot move it in the field. Every issued piece must
come back good, damaged or lost before closing; damaged charges a
stated share of replacement, lost charges it in full, and each
late day adds the urgency surcharge on wash value, capped at it.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.defence_common import (
    audit,
    bps_amount,
    create_row,
    date_text,
    fetch_coded,
    insert_child_row,
    parse_day,
    require_bps,
    require_pieces,
    require_span,
    round_div,
    stamp,
)
from linenloop.defence_contracts import fetch_contract
from linenloop.defence_kits import KIT_SELECT, quote_kit
from linenloop.defence_units import require_active_unit
from linenloop.errors import StateError, ValidationError
from linenloop.records import check_transition, record_status_change

_DEPLOYMENT_SELECT = (
    "SELECT x.*, u.code AS unit_code, k.code AS kit_code,"
    " c.code AS contract_code FROM defence_deployments x"
    " JOIN defence_units u ON u.id = x.unit_id"
    " JOIN defence_kits k ON k.id = x.kit_id"
    " JOIN defence_contracts c ON c.id = x.contract_id"
)
DEPLOYMENT_STATUSES = ("planned", "issued", "deployed", "returning", "closed", "cancelled")
_TRANSITIONS = {
    "planned": ("cancelled",),
    "issued": ("deployed", "returning"),
    "deployed": ("returning",),
    "returning": ("closed",),
    "closed": (),
    "cancelled": (),
}
# Return grading per item code: (good, damaged, lost).
ReturnSpec = dict[str, tuple[int, int, int]]


@mutation
def add_deployment(
    db: Database,
    actor: str,
    code: str,
    kit_code: str,
    personnel: int,
    starts_on: str,
    ends_on: str,
    damage_bps: int = 0,
) -> Row:
    """Plan a deployment, snapshotting the kit quote at headcount."""
    code = v.require_code(code, "deployment code")
    quote = quote_kit(db, kit_code, personnel)
    kit = fetch_coded(db, KIT_SELECT, kit_code, "kit")
    contract = fetch_contract(db, str(kit["contract_code"]))
    if contract["status"] != "active":
        raise StateError(
            f"contract {kit['contract_code']} is {contract['status']};"
            " deployments need an active contract"
        )
    require_active_unit(db, str(kit["unit_code"]))
    start, end = require_span(starts_on, ends_on, "deployment")
    if contract["ends_on"] and end > parse_day(str(contract["ends_on"]), "contract end"):
        raise StateError(f"deployment ends after contract {kit['contract_code']} expires")
    deployment_id = create_row(
        db,
        actor,
        "defence_deployments",
        "defence_deployment",
        "deployment",
        {
            "code": code,
            "kit_id": kit["id"],
            "unit_id": kit["unit_id"],
            "contract_id": contract["id"],
            "personnel": personnel,
            "starts_on": date_text(start),
            "ends_on": date_text(end),
            "damage_bps": require_bps(damage_bps, "damage basis points"),
            "status": "planned",
            "required_pieces": quote["total_pieces"],
            "wash_cents": quote["wash_cents"],
            "replacement_cents": quote["replacement_cents"],
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kit": kit_code, "personnel": personnel},
    )
    for line in cast("list[Row]", quote["lines"]):
        insert_child_row(
            db,
            "defence_deployment_lines",
            {
                "deployment_id": deployment_id,
                "item_id": line["item_id"],
                "required_qty": line["required_qty"],
                "unit_price_cents": line["unit_price_cents"],
                "replacement_cents": line["replacement_cents"],
            },
        )
    return get_deployment(db, code)


def get_deployment(db: Database, code: str) -> Row:
    deployment = fetch_coded(db, _DEPLOYMENT_SELECT, code, "deployment")
    deployment["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_deployment_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.deployment_id = ?"
        " ORDER BY i.code",
        (deployment["id"],),
    )
    accounted = sum(
        int(line["returned_good"]) + int(line["damaged"]) + int(line["lost"])
        for line in deployment["lines"]
    )
    deployment["accounted_pieces"] = accounted
    deployment["outstanding_pieces"] = int(deployment["issued_pieces"]) - accounted
    deployment["shortfall_pieces"] = int(deployment["required_pieces"]) - int(
        deployment["issued_pieces"]
    )
    return deployment


def _deployment_lines_by_item(db: Database, deployment_id: int) -> dict[str, Row]:
    rows = db.query(
        "SELECT l.*, i.code AS item_code FROM defence_deployment_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.deployment_id = ?",
        (deployment_id,),
    )
    return {str(row["item_code"]): row for row in rows}


@mutation
def issue_deployment(
    db: Database, actor: str, code: str, on: str, quantities: dict[str, int]
) -> Row:
    """Issue at most the required pieces; a short issue keeps its
    shortfall on the deployment, over-issue refuses as invented stock.
    """
    deployment = fetch_coded(db, _DEPLOYMENT_SELECT, code, "deployment")
    if deployment["status"] != "planned":
        raise StateError(f"deployment {code} is {deployment['status']}; only planned issues")
    issued_on = parse_day(on, "issued on")
    if issued_on > parse_day(str(deployment["ends_on"]), "deployment end"):
        raise StateError(f"deployment {code} already ended; issue would be backdating")
    if not quantities:
        raise ValidationError("an issue must name at least one item quantity")
    lines = _deployment_lines_by_item(db, int(deployment["id"]))
    total = 0
    for item_code, quantity in quantities.items():
        quantity = require_pieces(quantity, f"issued quantity for {item_code}", 1)
        line = lines.get(item_code)
        if line is None:
            raise ValidationError(f"deployment {code} carries no {item_code}")
        if quantity > int(line["required_qty"]):
            raise ValidationError(
                f"issuing {quantity} of {item_code} exceeds the required {line['required_qty']}"
            )
        db.execute(
            "UPDATE defence_deployment_lines SET issued_qty = ? WHERE id = ?",
            (quantity, line["id"]),
        )
        total += quantity
    db.execute(
        "UPDATE defence_deployments SET status = 'issued', issued_pieces = ?,"
        " issued_on = ? WHERE id = ?",
        (total, date_text(issued_on), deployment["id"]),
    )
    audit(
        db,
        actor,
        "defence_deployment.issue",
        "defence_deployment",
        int(deployment["id"]),
        {"code": code, "pieces": total},
    )
    return get_deployment(db, code)


@mutation
def return_deployment(db: Database, actor: str, code: str, on: str, grading: ReturnSpec) -> Row:
    """Grade a return tranche; charges recompute from cumulative
    counts, so a split return costs exactly what one return would.
    """
    deployment = fetch_coded(db, _DEPLOYMENT_SELECT, code, "deployment")
    if deployment["status"] not in ("issued", "deployed", "returning"):
        raise StateError(f"deployment {code} is {deployment['status']}; nothing to return")
    returned_on = parse_day(on, "returned on")
    if returned_on < parse_day(str(deployment["issued_on"]), "issued on"):
        raise ValidationError("return date is before the issue date")
    if not grading:
        raise ValidationError("a return must grade at least one item")
    lines = _deployment_lines_by_item(db, int(deployment["id"]))
    for item_code, (good, damaged, lost) in grading.items():
        good = require_pieces(good, f"good quantity for {item_code}")
        damaged = require_pieces(damaged, f"damaged quantity for {item_code}")
        lost = require_pieces(lost, f"lost quantity for {item_code}")
        line = lines.get(item_code)
        if line is None:
            raise ValidationError(f"deployment {code} carries no {item_code}")
        accounted = (
            int(line["returned_good"])
            + int(line["damaged"])
            + int(line["lost"])
            + good
            + damaged
            + lost
        )
        if accounted > int(line["issued_qty"]):
            raise ValidationError(
                f"grading {accounted} of {item_code} exceeds the {line['issued_qty']} issued"
            )
        db.execute(
            "UPDATE defence_deployment_lines SET returned_good = returned_good + ?,"
            " damaged = damaged + ?, lost = lost + ? WHERE id = ?",
            (good, damaged, lost, line["id"]),
        )
    _recompute_charges(db, deployment, returned_on)
    if deployment["status"] != "returning":
        db.execute(
            "UPDATE defence_deployments SET status = 'returning' WHERE id = ?", (deployment["id"],)
        )
    audit(
        db,
        actor,
        "defence_deployment.return",
        "defence_deployment",
        int(deployment["id"]),
        {"code": code, "on": date_text(returned_on)},
    )
    return get_deployment(db, code)


def _recompute_charges(db: Database, deployment: Row, returned_on: object) -> None:
    lines = _deployment_lines_by_item(db, int(deployment["id"])).values()
    damage = sum(
        round_div(
            int(line["damaged"]) * int(line["replacement_cents"]) * int(deployment["damage_bps"]),
            10_000,
        )
        for line in lines
    )
    loss = sum(int(line["lost"]) * int(line["replacement_cents"]) for line in lines)
    contract = fetch_contract(db, str(deployment["contract_code"]))
    late_days = max(
        0,
        (returned_on - parse_day(str(deployment["ends_on"]), "deployment end")).days,  # type: ignore[operator]
    )
    late_bps = min(int(contract["urgency_bps"]) * late_days, 10_000)
    late = bps_amount(int(deployment["wash_cents"]), late_bps)
    db.execute(
        "UPDATE defence_deployments SET damage_cents = ?, loss_cents = ?,"
        " late_cents = ?, charges_cents = ? WHERE id = ?",
        (damage, loss, late, damage + loss + late, deployment["id"]),
    )


@mutation
def set_deployment_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Deploy, cancel, or close once every issued piece is graded."""
    status = v.require_choice(status, DEPLOYMENT_STATUSES, "status")
    deployment = get_deployment(db, code)
    check_transition(str(deployment["status"]), status, _TRANSITIONS, "deployment", code)
    if status == "closed":
        if int(deployment["outstanding_pieces"]):
            raise StateError(
                f"deployment {code} still has {deployment['outstanding_pieces']}"
                " unaccounted piece(s); grade the return first"
            )
        closed_on = (
            parse_day(on, "closed on")
            if on
            else parse_day(str(deployment["ends_on"]), "deployment end")
        )
        db.execute(
            "UPDATE defence_deployments SET closed_on = ? WHERE id = ?",
            (date_text(closed_on), deployment["id"]),
        )
    record_status_change(
        db, actor, "defence_deployments", "defence_deployment", code, deployment, status
    )
    return get_deployment(db, code)
