"""Recycled-content claims drawn against verified output.

A claim is a public statement -- this product range, in this
period, contains this many grams of recycled fibre -- and public
statements are where circularity programmes go to die. So a claim
names one verified output batch, a product reference, an explicit
period, the product grams the claim covers and the claimed
recycled grams inside them, with the content rate in basis points
derived exactly and an evidence reference required. Claimed grams
may never exceed the product grams they are claimed within.

Draft claims may be prepared freely, but verification is a
second-person act and enforces the conservation rule that
matters: verified plus published claims against a batch may never
exceed its verified net output. Two drafts can each look honest
and still double-spend the same fibre; the second verification
refuses, naming the remaining grams. Publishing a verified claim
stamps the date it went public, and a published claim is final --
retracting one is a new statement, not an edit to history.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import CLAIM_KINDS, require_grams, require_period
from linenloop.circular_outputs import claimed_grams, get_output_batch
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    require_second_person,
    stamp,
)

CLAIM_STATUSES = ("draft", "verified", "published", "rejected")
_CLAIM_SELECT = (
    "SELECT x.*, b.code AS output_batch_code, b.fibre_kind AS fibre_kind,"
    " b.net_grams AS batch_net_grams FROM circular_claims x"
    " JOIN circular_output_batches b ON b.id = x.output_batch_id"
)


@mutation
def add_claim(
    db: Database,
    actor: str,
    code: str,
    output_batch_code: str,
    claim_kind: str,
    product_ref: str,
    period_start_on: str,
    period_end_on: str,
    product_grams: int,
    claimed_grams_amount: int,
    evidence_ref: str,
) -> Row:
    code = v.require_code(code, "claim code")
    batch = get_output_batch(db, output_batch_code)
    if batch["status"] != "verified":
        raise StateError(
            f"output batch {output_batch_code} is {batch['status']};"
            " claims draw only on verified output"
        )
    kind = v.require_choice(claim_kind, CLAIM_KINDS, "claim kind")
    start, end = require_period(period_start_on, period_end_on)
    product = require_grams(product_grams, "product grams", 1)
    claimed = require_grams(claimed_grams_amount, "claimed grams", 1)
    if claimed > product:
        raise ValidationError(
            f"claimed grams {claimed} exceed product grams {product};"
            " content cannot pass one hundred percent"
        )
    if claimed > int(batch["net_grams"]):
        raise ValidationError(
            f"claimed grams {claimed} exceed the batch net output of {batch['net_grams']} grams"
        )
    create_coded(
        db,
        actor,
        "circular_claims",
        "circular_claim",
        "recycled-content claim",
        {
            "code": code,
            "output_batch_id": batch["id"],
            "claim_kind": kind,
            "product_ref": v.require_text(product_ref, "product reference"),
            "period_start_on": start.isoformat(),
            "period_end_on": end.isoformat(),
            "product_grams": product,
            "claimed_grams": claimed,
            "content_bps": ratio_bps(claimed, product),
            "evidence_ref": v.require_text(evidence_ref, "evidence reference"),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "output_batch": output_batch_code, "claimed_grams": claimed},
    )
    return claim_detail(db, code)


def get_claim(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CLAIM_SELECT, code, "recycled-content claim")


def claim_detail(db: Database, code: str) -> Row:
    """One claim with the batch drawdown it sits inside."""
    claim = get_claim(db, code)
    drawn = claimed_grams(db, int(claim["output_batch_id"]))
    claim["batch_claimed_grams"] = drawn
    claim["batch_unclaimed_grams"] = int(claim["batch_net_grams"]) - drawn
    return claim


@mutation
def decide_claim(
    db: Database,
    actor: str,
    code: str,
    decision: str,
    on: str,
    reason: str = "",
) -> Row:
    """Verify or reject a draft claim, second person either way.

    Verification enforces conservation against the batch: claims
    already verified or published plus this one may never exceed
    verified net output, however honest each draft looked alone.
    """
    claim = get_claim(db, code)
    if claim["status"] != "draft":
        raise StateError(f"claim {code} is {claim['status']}, not draft")
    target = v.require_choice(decision, ("verified", "rejected"), "decision")
    require_second_person(actor, str(claim["created_by"]), f"deciding claim {code}")
    day = v.parse_date(on, "decided on")
    if target == "rejected" and not reason.strip():
        raise ValidationError(f"rejecting claim {code} needs a reason")
    if target == "verified":
        drawn = claimed_grams(db, int(claim["output_batch_id"]))
        remaining = int(claim["batch_net_grams"]) - drawn
        if int(claim["claimed_grams"]) > remaining:
            raise ConflictError(
                f"claim {code} claims {claim['claimed_grams']} grams but only"
                f" {remaining} unclaimed grams remain on batch"
                f" {claim['output_batch_code']}; claims never exceed verified output"
            )
    db.execute(
        "UPDATE circular_claims SET status = ?, verified_by = ?,"
        " verified_on = ?, rejection_reason = ? WHERE id = ?",
        (
            target,
            actor,
            day.isoformat(),
            v.optional_text(reason, "rejection reason", 500),
            claim["id"],
        ),
    )
    audit_row(
        db,
        actor,
        f"circular_claim.{target}",
        "circular_claim",
        int(claim["id"]),
        {"code": code, "claimed_grams": claim["claimed_grams"]},
    )
    detail = claim_detail(db, code)
    detail["rejected"] = target == "rejected"
    return detail


@mutation
def publish_claim(db: Database, actor: str, code: str, on: str) -> Row:
    """Publish a verified claim on an explicit date."""
    claim = get_claim(db, code)
    if claim["status"] != "verified":
        raise StateError(f"claim {code} is {claim['status']}, not verified")
    day = v.parse_date(on, "published on")
    if day.isoformat() < str(claim["verified_on"]):
        raise ValidationError(
            f"published on must not be before verified on ({claim['verified_on']})"
        )
    db.execute(
        "UPDATE circular_claims SET status = 'published', published_on = ? WHERE id = ?",
        (day.isoformat(), claim["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_claim.publish",
        "circular_claim",
        int(claim["id"]),
        {"code": code, "published_on": day.isoformat()},
    )
    return claim_detail(db, code)
