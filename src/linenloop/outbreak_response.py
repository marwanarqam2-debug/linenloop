"""Outbreak response: actions, enhanced protocol, containment.

Containment requires the enhanced protocol live and the laundry
and quarantine actions decided. Enhanced laundry completes by
activating the protocol, not by ticking the action."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.healthcare_common import (
    checked_moment,
    parse_moment_text,
    require_cents,
    update_row,
)
from linenloop.outbreaks import (
    ACTION_KINDS,
    _check_enhanced_protocol,
    get_outbreak,
)
from linenloop.ward_protocols import activate_protocol_for_outbreak

_UNWAIVABLE = ("enhanced_laundry", "quarantine_stock")


def action_row(db: Database, outbreak: Row, kind: str) -> Row:
    kind = v.require_choice(kind, ACTION_KINDS, "action kind")
    row = db.query_one(
        "SELECT * FROM outbreak_actions WHERE outbreak_id = ? AND kind = ?",
        (outbreak["id"], kind),
    )
    if row is None:
        raise NotFoundError(f"outbreak {outbreak['code']} has no {kind} action")
    return row


@mutation
def decide_outbreak_action(
    db: Database,
    actor: str,
    outbreak_code: str,
    kind: str,
    decision: str,
    at: str,
    note: str = "",
    cost_cents: int = 0,
) -> Row:
    """Complete or waive one response action, with its cost in cents."""
    decision = v.require_choice(decision, ("done", "waived"), "decision")
    outbreak = get_outbreak(db, outbreak_code)
    if outbreak["status"] in ("cleared", "closed"):
        raise StateError(f"outbreak {outbreak_code} is {outbreak['status']}")
    action = action_row(db, outbreak, kind)
    if action["status"] != "pending":
        raise StateError(f"action {kind} is already {action['status']}")
    if decision == "waived":
        if kind in _UNWAIVABLE and outbreak["severity"] in ("high", "critical"):
            raise ConflictError(f"{kind} cannot be waived for a {outbreak['severity']} outbreak")
        if not note.strip():
            raise ValidationError("a waived action needs a note")
        if cost_cents:
            raise ValidationError("a waived action carries no cost")
    if (
        kind == "enhanced_laundry"
        and decision == "done"
        and (not outbreak["enhanced_activated_at"])
    ):
        raise ConflictError(
            "enhanced laundry is done by activating the enhanced protocol,"
            " not by ticking the action"
        )
    if kind == "clearance_review":
        raise ConflictError("clearance review completes by clearing the outbreak")
    update_row(
        db,
        "outbreak_actions",
        int(action["id"]),
        {
            "status": decision,
            "done_at": checked_moment(at, "at"),
            "done_by": actor,
            "note": v.optional_text(note, "note", 1000),
            "cost_cents": require_cents(cost_cents, "action cost"),
        },
    )
    db.audit(
        actor,
        "outbreak.action",
        "outbreak",
        int(outbreak["id"]),
        {"code": outbreak_code, "kind": kind, "decision": decision},
    )
    return get_outbreak(db, outbreak_code)


@mutation
def activate_enhanced_protocol(
    db: Database, actor: str, outbreak_code: str, protocol_code: str, at: str
) -> Row:
    """Switch on the enhanced protocol for a declared outbreak."""
    outbreak = get_outbreak(db, outbreak_code)
    if outbreak["status"] not in ("declared", "contained"):
        raise StateError(f"outbreak {outbreak_code} is {outbreak['status']}")
    if outbreak["enhanced_activated_at"]:
        raise StateError(
            f"outbreak {outbreak_code} already runs enhanced protocol"
            f" {outbreak['enhanced_protocol_code']}"
        )
    protocol = _check_enhanced_protocol(
        db,
        protocol_code,
        int(outbreak["customer_id"]),
        int(outbreak["site_id"]) if outbreak["site_id"] else None,
        str(outbreak["ward_type"]),
    )
    activate_protocol_for_outbreak(db, actor, protocol_code)
    update_row(
        db,
        "outbreaks",
        int(outbreak["id"]),
        {
            "enhanced_protocol_id": int(protocol["id"]),
            "enhanced_activated_at": checked_moment(at, "at"),
        },
    )
    action = action_row(db, outbreak, "enhanced_laundry")
    if action["status"] == "pending":
        update_row(
            db,
            "outbreak_actions",
            int(action["id"]),
            {
                "status": "done",
                "done_at": checked_moment(at, "at"),
                "done_by": actor,
            },
        )
    db.audit(
        actor,
        "outbreak.enhanced_protocol",
        "outbreak",
        int(outbreak["id"]),
        {"code": outbreak_code, "protocol": protocol_code},
    )
    return get_outbreak(db, outbreak_code)


@mutation
def contain_outbreak(db: Database, actor: str, code: str, at: str) -> Row:
    outbreak = get_outbreak(db, code)
    if outbreak["status"] != "declared":
        raise StateError(f"outbreak {code} is {outbreak['status']}, not declared")
    if not outbreak["enhanced_activated_at"]:
        raise ConflictError(
            f"outbreak {code} cannot be contained before its enhanced protocol is active"
        )
    for kind in _UNWAIVABLE:
        action = action_row(db, outbreak, kind)
        if action["status"] == "pending":
            raise ConflictError(f"outbreak {code} still owes {kind}")
    if parse_moment_text(at, "at") < parse_moment_text(str(outbreak["declared_at"]), "declared at"):
        raise ValidationError("contained at must not be before declared at")
    update_row(
        db,
        "outbreaks",
        int(outbreak["id"]),
        {
            "status": "contained",
            "contained_at": checked_moment(at, "at"),
        },
    )
    db.audit(actor, "outbreak.contain", "outbreak", int(outbreak["id"]), {"code": code})
    return get_outbreak(db, code)
