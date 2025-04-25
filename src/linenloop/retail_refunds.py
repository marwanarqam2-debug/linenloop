"""Refunds and chargebacks against consumer orders.

One case record, two kinds. A refund is requested, decided by
someone other than its requester, then paid by cash from an open
till, back to card with a reference, or as store credit minted as
loyalty points at one point per cent. A chargeback arrives from
the card scheme already opened, carries its fee, and is decided
won or lost; losing returns the amount to the consumer through
the scheme, so it counts against the order exactly like a paid
refund, fee stated separately and never netted silently.

Exposure is capped in aggregate: requested, approved, paid and
open or lost cases together may never exceed what the order was
paid. Paying a refund or losing a chargeback claws back the
points that spend earned, proportionally and capped at the
member's balance, with the amount taken stated on the case.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.retail_common import (
    REFUND_KINDS,
    audit,
    create_row,
    get_row,
    parse_day,
    require_cents,
    stamp,
)
from linenloop.retail_loyalty import apply_points, clawback_points
from linenloop.retail_members import get_member_row
from linenloop.retail_orders import get_order_row
from linenloop.retail_tills import require_open_till

_SELECT = (
    "SELECT x.*, o.code AS order_code, o.member_id, o.store_id"
    " FROM retail_refunds x JOIN retail_orders o ON o.id = x.order_id"
)
_PAY_TENDERS = ("cash", "card", "store_credit")
_LIVE_STATUSES = ("requested", "approved", "paid", "opened", "lost")


def get_refund(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "refund case")


def _exposure(db: Database, order_id: int) -> int:
    marks = ",".join(f"'{status}'" for status in _LIVE_STATUSES)
    row = db.query_one(
        f"SELECT COALESCE(SUM(amount_cents), 0) AS total FROM retail_refunds"  # noqa: S608
        f" WHERE order_id = ? AND status IN ({marks})",
        (order_id,),
    )
    return int(row["total"]) if row else 0


@mutation
def open_refund_case(
    db: Database,
    actor: str,
    code: str,
    order_code: str,
    kind: str,
    amount_cents: int,
    on_date: str,
    reason: str,
    fee_cents: int = 0,
) -> Row:
    """Request a refund, or record a chargeback the scheme opened."""
    code = v.require_code(code, "refund case code")
    order = get_order_row(db, order_code)
    kind = v.require_choice(kind, REFUND_KINDS, "kind")
    amount = require_cents(amount_cents, "amount", 1)
    fee = require_cents(fee_cents, "fee", 0)
    if kind == "refund" and fee:
        raise ValidationError("a refund carries no scheme fee; fees belong to chargebacks")
    parse_day(on_date, "on")
    if not reason.strip():
        raise ValidationError("a refund case needs a reason")
    room = int(order["paid_cents"]) - _exposure(db, int(order["id"]))
    if amount > room:
        raise ValidationError(
            f"case of {amount} cents exceeds the {room} cents of order"
            f" {order_code} not already under a refund or chargeback case"
        )
    create_row(
        db,
        actor,
        "retail_refunds",
        "retail_refund",
        "refund case",
        {
            "code": code,
            "order_id": order["id"],
            "kind": kind,
            "status": "requested" if kind == "refund" else "opened",
            "amount_cents": amount,
            "fee_cents": fee,
            "reason": v.require_text(reason, "reason", 500),
            "requested_by": actor,
            "requested_on": on_date.strip(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "order": order_code, "kind": kind, "amount_cents": amount},
    )
    return get_refund(db, code)


def _settle_case(db: Database, actor: str, case: Row, on_date: str, reference: str) -> int:
    """Count a paid refund / lost chargeback against its order.

    Returns points clawed back. The order mirror moves by the case
    amount exactly; a chargeback fee is the house's cost, stated
    on the case, never added to what the consumer got back.
    """
    order = get_order_row(db, str(case["order_code"]))
    db.execute(
        "UPDATE retail_orders SET refunded_cents = refunded_cents + ? WHERE id = ?",
        (case["amount_cents"], order["id"]),
    )
    total = int(order["total_cents"])
    earned = int(order["points_earned"])
    wanted = (earned * int(case["amount_cents"])) // total if total else 0
    member = get_member_row(db, str(order["member_code"]))
    taken = clawback_points(
        db,
        actor,
        member,
        wanted,
        on_date,
        reference,
        f"points reversed on {case['kind']} {case['code']}",
    )
    db.execute(
        "UPDATE retail_refunds SET points_clawed_back = ? WHERE id = ?",
        (taken, case["id"]),
    )
    return taken


@mutation
def decide_refund_case(db: Database, actor: str, code: str, decision: str, on_date: str) -> Row:
    """Approve/reject a refund (segregated) or win/lose a chargeback."""
    case = get_refund(db, code)
    decision = v.require_choice(decision, ("approved", "rejected", "won", "lost"), "decision")
    parse_day(on_date, "on")
    if case["kind"] == "refund":
        if case["status"] != "requested":
            raise StateError(f"refund {code} is {case['status']}; it cannot be decided again")
        if decision not in ("approved", "rejected"):
            raise ValidationError("a refund is decided approved or rejected")
        if actor == case["requested_by"]:
            raise StateError(f"refund {code} cannot be decided by its requester")
    else:
        if case["status"] != "opened":
            raise StateError(f"chargeback {code} is {case['status']}; it is already decided")
        if decision not in ("won", "lost"):
            raise ValidationError("a chargeback is decided won or lost")
    db.execute(
        "UPDATE retail_refunds SET status = ?, decided_by = ?, decided_on = ? WHERE id = ?",
        (decision, actor, on_date.strip(), case["id"]),
    )
    audit(
        db,
        actor,
        "retail_refund.decide",
        "retail_refund",
        int(case["id"]),
        {"code": code, "kind": case["kind"], "decision": decision},
    )
    if decision == "lost":
        _settle_case(db, actor, case, on_date.strip(), f"chargeback-{code}")
    return get_refund(db, code)


@mutation
def pay_refund(
    db: Database,
    actor: str,
    code: str,
    tender: str,
    on_date: str,
    till_code: str = "",
    reference: str = "",
) -> Row:
    """Pay an approved refund: till cash, card, or store credit."""
    case = get_refund(db, code)
    if case["kind"] != "refund" or case["status"] != "approved":
        raise StateError(
            f"case {code} is a {case['kind']} in state {case['status']};"
            " only an approved refund is paid here"
        )
    tender = v.require_choice(tender, _PAY_TENDERS, "tender")
    parse_day(on_date, "on")
    till_id: int | None = None
    if tender == "cash":
        if not till_code.strip():
            raise ValidationError("a cash refund names the open till it leaves from")
        till_id = int(require_open_till(db, till_code.strip(), int(case["store_id"]))["id"])
    elif tender == "card" and not reference.strip():
        raise ValidationError("a card refund needs its processor reference")
    db.execute(
        "UPDATE retail_refunds SET status = 'paid', pay_tender = ?,"
        " pay_till_session_id = ?, paid_on = ?, reference = ? WHERE id = ?",
        (
            tender,
            till_id,
            on_date.strip(),
            v.optional_text(reference, "reference", 100),
            case["id"],
        ),
    )
    audit(
        db,
        actor,
        "retail_refund.pay",
        "retail_refund",
        int(case["id"]),
        {"code": code, "tender": tender, "amount_cents": case["amount_cents"]},
    )
    _settle_case(db, actor, case, on_date.strip(), f"refund-{code}")
    if tender == "store_credit":
        order = get_order_row(db, str(case["order_code"]))
        member = get_member_row(db, str(order["member_code"]))
        apply_points(
            db,
            actor,
            member,
            "refund_credit",
            int(case["amount_cents"]),
            on_date.strip(),
            f"refund-{code}",
            "store credit for refund",
        )
    return get_refund(db, code)
