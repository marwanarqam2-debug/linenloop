"""Call-offs: orders drawn against a framework ceiling.

A call-off is one order under a framework -- a title, a service
kind, a period inside the framework term and a value in cents.
Draft call-offs may carry priced lines (quantity times unit price,
exact); the lines may never sum past the value, and activation
requires them to sum to it exactly when lines exist, so the priced
breakdown and the committed value cannot drift apart. Activation
is the moment money commits: the framework must be active and its
headroom must cover the value. Deliveries accumulate against the
value and complete the call-off when they reach it; completing
early records an underspend, cancelling is only for work that
never delivered anything.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_budgets import get_budget_year
from linenloop.civic_common import (
    insert_child_row,
    ratio_bps,
    reference_code,
    require_cents,
    require_count,
    stamp,
)
from linenloop.civic_frameworks import recompute_committed, require_framework, require_within_term
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    check_transition,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

SERVICE_KINDS = ("rental", "laundry", "tenancy_packs", "void_services", "mixed")
CALLOFF_STATUSES = ("draft", "active", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
MOVE_KINDS = ("activate", "deliver", "complete", "cancel")

_SELECT = (
    "SELECT x.*, f.code AS framework_code, f.ceiling_cents AS ceiling_cents,"
    " b.code AS budget_code FROM civic_calloffs x"
    " JOIN civic_frameworks f ON f.id = x.framework_id"
    " LEFT JOIN civic_budget_years b ON b.id = x.budget_year_id"
)


@mutation
def add_calloff(
    db: Database,
    actor: str,
    code: str,
    framework_code: str,
    title: str,
    service_kind: str,
    starts_on: str,
    ends_on: str,
    value_cents: int,
    budget_code: str = "",
) -> Row:
    code = v.require_code(code, "call-off code")
    start, end = v.parse_period(starts_on, ends_on)
    framework = require_framework(db, framework_code)
    require_within_term(framework, start.isoformat(), end.isoformat(), "call-off")
    budget_id: int | None = None
    if budget_code:
        budget = get_budget_year(db, budget_code)
        if not str(budget["starts_on"]) <= start.isoformat() <= str(budget["ends_on"]):
            raise ValidationError(
                f"call-off starts {start} outside budget year {budget_code}"
                f" {budget['starts_on']}..{budget['ends_on']}"
            )
        budget_id = int(budget["id"])
    create_coded(
        db,
        actor,
        "civic_calloffs",
        "civic_calloff",
        "call-off",
        {
            "code": code,
            "framework_id": int(framework["id"]),
            "budget_year_id": budget_id,
            "title": v.require_text(title, "call-off title"),
            "service_kind": v.require_choice(service_kind, SERVICE_KINDS, "service kind"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "value_cents": require_cents(value_cents, "call-off value cents", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_calloff(db, code)


def _calloff_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "call-off")


def calloff_lines(db: Database, calloff_id: int, limit: int = 10000) -> list[Row]:
    return list_child_rows(db, "civic_calloff_lines", "calloff_id", calloff_id, limit)


def get_calloff(db: Database, code: str) -> Row:
    calloff = _calloff_row(db, code)
    lines = calloff_lines(db, int(calloff["id"]))
    calloff["lines"] = lines
    calloff["lines_cents"] = sum(int(line["line_cents"]) for line in lines)
    calloff["remaining_cents"] = int(calloff["value_cents"]) - int(calloff["delivered_cents"])
    calloff["delivered_bps"] = ratio_bps(
        int(calloff["delivered_cents"]), int(calloff["value_cents"])
    )
    return calloff


def list_calloffs(
    db: Database,
    framework_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CALLOFF_STATUSES)
    return list_select(
        db,
        _SELECT,
        "f.code, x.code",
        limit,
        ("f.code", framework_code or None),
        ("x.status", cleaned),
    )


@mutation
def add_calloff_line(
    db: Database,
    actor: str,
    calloff_code: str,
    item_code: str,
    quantity: int,
    unit_price_cents: int,
    description: str = "",
) -> Row:
    item = reference_code(item_code, "item code")
    qty = require_count(quantity, "quantity", 1)
    unit = require_cents(unit_price_cents, "unit price cents")
    calloff = _calloff_row(db, calloff_code)
    if calloff["status"] != "draft":
        raise StateError(
            f"call-off {calloff_code} is {calloff['status']}; lines need a draft call-off"
        )
    line_cents = qty * unit
    lines_total = sum(int(line["line_cents"]) for line in calloff_lines(db, int(calloff["id"])))
    if lines_total + line_cents > int(calloff["value_cents"]):
        raise ValidationError(
            f"call-off lines would total {lines_total + line_cents} cents, more than"
            f" the {calloff['value_cents']} cent value of {calloff_code}"
        )
    insert_child_row(
        db,
        "civic_calloff_lines",
        {
            "calloff_id": int(calloff["id"]),
            "item_code": item,
            "description": v.optional_text(description, "line description"),
            "quantity": qty,
            "unit_price_cents": unit,
            "line_cents": line_cents,
        },
    )
    audit_row(
        db,
        actor,
        "civic_calloff.line_add",
        "civic_calloff",
        int(calloff["id"]),
        {"code": calloff_code, "item_code": item, "line_cents": line_cents},
    )
    return get_calloff(db, calloff_code)


def _activate(db: Database, actor: str, calloff: Row, code: str, day: str) -> None:
    check_transition(str(calloff["status"]), "active", _TRANSITIONS, "call-off", code)
    framework = require_framework(db, str(calloff["framework_code"]), active=True)
    lines = calloff_lines(db, int(calloff["id"]))
    lines_total = sum(int(line["line_cents"]) for line in lines)
    if lines and lines_total != int(calloff["value_cents"]):
        raise ConflictError(
            f"call-off {code} lines total {lines_total} cents, not its"
            f" {calloff['value_cents']} cent value; price it exactly before activating"
        )
    headroom = int(framework["ceiling_cents"]) - int(framework["committed_cents"])
    if int(calloff["value_cents"]) > headroom:
        raise ConflictError(
            f"call-off {code} value {calloff['value_cents']} cents exceeds framework"
            f" {calloff['framework_code']} headroom {headroom} cents"
        )
    move_status(
        db,
        actor,
        "civic_calloffs",
        "civic_calloff",
        "call-off",
        calloff,
        "active",
        _TRANSITIONS,
        extra={"activated_on": day},
    )
    recompute_committed(db, int(calloff["framework_id"]))


def _deliver(
    db: Database, actor: str, calloff: Row, code: str, amount_cents: int, day: str
) -> None:
    if calloff["status"] != "active":
        raise StateError(
            f"call-off {code} is {calloff['status']}; deliveries need an active call-off"
        )
    amount = require_cents(amount_cents, "delivered cents", 1)
    delivered = int(calloff["delivered_cents"]) + amount
    if delivered > int(calloff["value_cents"]):
        raise ValidationError(
            f"delivery would total {delivered} cents, more than the"
            f" {calloff['value_cents']} cent value of call-off {code}"
        )
    db.execute(
        "UPDATE civic_calloffs SET delivered_cents = ? WHERE id = ?",
        (delivered, calloff["id"]),
    )
    audit_row(
        db,
        actor,
        "civic_calloff.deliver",
        "civic_calloff",
        int(calloff["id"]),
        {"code": code, "amount_cents": amount, "delivered_cents": delivered, "on": day},
    )
    if delivered == int(calloff["value_cents"]):
        move_status(
            db,
            actor,
            "civic_calloffs",
            "civic_calloff",
            "call-off",
            calloff,
            "completed",
            _TRANSITIONS,
            extra={"completed_on": day},
        )
        recompute_committed(db, int(calloff["framework_id"]))


@mutation
def move_calloff(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    amount_cents: int = 0,
    on: str = "",
) -> Row:
    """Activate, deliver against, complete or cancel one call-off."""
    move = v.require_choice(kind, MOVE_KINDS, "call-off move kind")
    day = v.parse_date(on, "move date").isoformat() if on else ""
    if move in ("activate", "deliver") and not day:
        raise ValidationError(f"call-off {move} needs an explicit --on date")
    calloff = _calloff_row(db, code)
    if move == "activate":
        _activate(db, actor, calloff, code, day)
    elif move == "deliver":
        _deliver(db, actor, calloff, code, amount_cents, day)
    elif move == "complete":
        if int(calloff["delivered_cents"]) == 0:
            raise StateError(f"call-off {code} delivered nothing; cancel it instead")
        move_status(
            db,
            actor,
            "civic_calloffs",
            "civic_calloff",
            "call-off",
            calloff,
            "completed",
            _TRANSITIONS,
            extra={"completed_on": day},
        )
        recompute_committed(db, int(calloff["framework_id"]))
    else:
        if int(calloff["delivered_cents"]) > 0:
            raise StateError(
                f"call-off {code} has delivered {calloff['delivered_cents']} cents;"
                " complete it instead of cancelling"
            )
        move_status(
            db,
            actor,
            "civic_calloffs",
            "civic_calloff",
            "call-off",
            calloff,
            "cancelled",
            _TRANSITIONS,
        )
        recompute_committed(db, int(calloff["framework_id"]))
    return get_calloff(db, code)
