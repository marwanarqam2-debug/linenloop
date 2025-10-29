"""Credit-insurance claims: loss, excess, indemnity, recovery.

A claim attaches to the customer's live insured limit on the day
it is filed and snapshots the policy excess, so a later policy
change cannot move a filed claim. Eligible loss is the loss capped
at the insured limit less the excess; covered is the indemnity
share of eligible, rounded once. Claims move
``notified -> assessed -> approved -> paid -> closed`` (rejection
and early closure are the exits); approval is second-person
against the filer and refuses to breach the policy aggregate.
Recovery after payment splits between insurer and house by the
indemnity share of the cumulative recovery, capped at what the
insurer paid, so insurer plus retained always equals recovered
exactly -- never a cent created by rounding each instalment.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import (
    bps_share,
    customer_code,
    invoice_code,
    require_cents,
    require_second_person,
    stamp,
)
from linenloop.capital_policies import covered_amount, get_policy, require_live_limit
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    check_transition,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    sum_query,
)

CLAIM_STATUSES = ("notified", "assessed", "approved", "rejected", "paid", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "notified": ("assessed", "closed"),
    "assessed": ("approved", "rejected"),
    "approved": ("paid",),
    "rejected": ("closed",),
    "paid": ("closed",),
    "closed": (),
}

_SELECT = (
    "SELECT x.*, p.code AS policy_code, l.code AS limit_code"
    " FROM capital_claims x JOIN capital_policies p ON p.id = x.policy_id"
    " JOIN capital_insured_limits l ON l.id = x.limit_id"
)


@mutation
def file_claim(
    db: Database,
    actor: str,
    code: str,
    customer: str,
    invoice: str,
    loss_cents: int,
    filed_on: str,
) -> Row:
    code = v.require_code(code, "claim code")
    customer = customer_code(customer)
    invoice = invoice_code(invoice)
    loss = require_cents(loss_cents, "loss cents", 1)
    day = v.parse_date(filed_on, "filed on").isoformat()
    limit_row = require_live_limit(db, customer, day)
    policy = get_policy(db, str(limit_row["policy_code"]))
    excess = int(policy["excess_cents"])
    eligible, covered = covered_amount(
        loss, int(limit_row["limit_cents"]), excess, int(policy["indemnity_bps"])
    )
    create_coded(
        db,
        actor,
        "capital_claims",
        "capital_claim",
        "credit claim",
        {
            "code": code,
            "policy_id": int(policy["id"]),
            "limit_id": int(limit_row["id"]),
            "customer_code": customer,
            "invoice_code": invoice,
            "loss_cents": loss,
            "excess_cents": excess,
            "eligible_cents": eligible,
            "covered_cents": covered,
            "filed_on": day,
            "filed_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "customer_code": customer, "covered_cents": covered},
    )
    return get_claim(db, code)


def get_claim(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "credit claim")


def list_claims(
    db: Database,
    status: str | None = None,
    customer: str | None = None,
    policy_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CLAIM_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.filed_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.customer_code", customer or None),
        ("p.code", policy_code or None),
    )


def _move(db: Database, actor: str, claim: Row, status: str, **extra: object) -> None:
    move_status(
        db,
        actor,
        "capital_claims",
        "capital_claim",
        "credit claim",
        claim,
        status,
        _TRANSITIONS,
        extra=extra or None,
    )


@mutation
def assess_claim(db: Database, actor: str, code: str, on: str) -> Row:
    """Recompute eligible/covered from the snapshotted terms."""
    day = v.parse_date(on, "assessed on").isoformat()
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), "assessed", _TRANSITIONS, "credit claim", code)
    policy = get_policy(db, str(claim["policy_code"]))
    limit_row = db.query_one(
        "SELECT limit_cents FROM capital_insured_limits WHERE id = ?", (claim["limit_id"],)
    )
    eligible, covered = covered_amount(
        int(claim["loss_cents"]),
        int(limit_row["limit_cents"]) if limit_row else 0,
        int(claim["excess_cents"]),
        int(policy["indemnity_bps"]),
    )
    db.execute(
        "UPDATE capital_claims SET eligible_cents = ?, covered_cents = ? WHERE id = ?",
        (eligible, covered, claim["id"]),
    )
    _move(db, actor, claim, "assessed", assessed_on=day)
    return get_claim(db, code)


@mutation
def decide_claim(db: Database, actor: str, code: str, decision: str, on: str) -> Row:
    """Approve or reject an assessed claim; never the filer."""
    target = v.require_choice(decision, ("approved", "rejected"), "decision")
    day = v.parse_date(on, "decided on").isoformat()
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), target, _TRANSITIONS, "credit claim", code)
    require_second_person(actor, str(claim["filed_by"]), f"claim {code} decision")
    if target == "approved":
        if int(claim["covered_cents"]) == 0:
            raise StateError(f"claim {code} covers nothing after excess; it cannot be approved")
        policy = get_policy(db, str(claim["policy_code"]))
        committed = sum_query(
            db,
            "SELECT COALESCE(SUM(covered_cents), 0) AS total FROM capital_claims"
            " WHERE policy_id = ? AND status IN ('approved', 'paid', 'closed') AND id <> ?",
            (claim["policy_id"], claim["id"]),
        )
        if committed + int(claim["covered_cents"]) > int(policy["aggregate_limit_cents"]):
            raise ConflictError(
                f"approving claim {code} breaches policy {claim['policy_code']} aggregate"
                f" limit {policy['aggregate_limit_cents']} cents"
                f" (already committed {committed} cents)"
            )
    _move(db, actor, claim, target, decided_by=actor, decided_on=day)
    return get_claim(db, code)


@mutation
def pay_claim(db: Database, actor: str, code: str, paid_cents: int, on: str) -> Row:
    day = v.parse_date(on, "paid on").isoformat()
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), "paid", _TRANSITIONS, "credit claim", code)
    paid = require_cents(paid_cents, "paid cents", 1)
    if paid > int(claim["covered_cents"]):
        raise ValidationError(
            f"paid cents {paid} exceeds covered cents {claim['covered_cents']} on claim {code}"
        )
    _move(db, actor, claim, "paid", paid_cents=paid, paid_on=day)
    return get_claim(db, code)


@mutation
def record_recovery(db: Database, actor: str, code: str, amount_cents: int, on: str) -> Row:
    """Record a recovery instalment; the split stays exact.

    The insurer's share is the indemnity share of the cumulative
    recovery capped at the amount paid; the house retains the
    rest. Recomputing from the cumulative total each time means
    instalments cannot drift a cent from the whole.
    """
    v.parse_date(on, "recovery date")
    amount = require_cents(amount_cents, "recovery cents", 1)
    claim = get_claim(db, code)
    if claim["status"] != "paid":
        raise StateError(f"claim {code} is {claim['status']}; recovery needs a paid claim")
    recovered = int(claim["recovered_cents"]) + amount
    if recovered > int(claim["loss_cents"]):
        raise ValidationError(
            f"recovery would total {recovered} cents, more than the"
            f" {claim['loss_cents']} cent loss on claim {code}"
        )
    policy = get_policy(db, str(claim["policy_code"]))
    insurer = min(int(claim["paid_cents"]), bps_share(recovered, int(policy["indemnity_bps"])))
    retained = recovered - insurer
    db.execute(
        "UPDATE capital_claims SET recovered_cents = ?, insurer_recovery_cents = ?,"
        " retained_recovery_cents = ? WHERE id = ?",
        (recovered, insurer, retained, claim["id"]),
    )
    audit_row(
        db,
        actor,
        "capital_claim.recovery",
        "capital_claim",
        int(claim["id"]),
        {
            "code": code,
            "amount_cents": amount,
            "recovered_cents": recovered,
            "insurer_recovery_cents": insurer,
            "retained_recovery_cents": retained,
            "on": on,
        },
    )
    return get_claim(db, code)


@mutation
def close_claim(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "closed on").isoformat()
    claim = get_claim(db, code)
    _move(db, actor, claim, "closed", closed_on=day)
    return get_claim(db, code)
