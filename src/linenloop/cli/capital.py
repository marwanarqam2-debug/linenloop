"""Capital command group: credit insurance and factoring.

Money flags are integer cents and rates basis points, named so
(``--limit-cents``, ``--advance-bps``), because cover and
settlement must be reproducible to the cent from the command
line. Exit 1 is the negative answer: an exposure that is not
fully covered, a settlement that leaves a repayment or a factor
loss. Dates decisions depend on are explicit flags; nothing reads
the clock. Facilities, covenants, packs and the overview live in
:mod:`linenloop.cli.capital_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import capital_claims, capital_factoring, capital_policies, capital_settlement
from linenloop.cli import common as c
from linenloop.cli.capital_ops import register_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
po, cl, fa, se = capital_policies, capital_claims, capital_factoring, capital_settlement


def _settle(db: Database, a: Args) -> Result:
    result = se.settle_batch(db, c.actor_from(a), a.code, a.on)
    negative = int(result["repayment_cents"]) > 0 or int(result["factor_loss_cents"]) > 0
    return result, 1 if negative else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "capital",
        "credit insurance, factoring, covenants and investor reporting",
    )
    c.register_table(
        group,
        {
            "policy-add": (
                "draft a trade-credit insurance policy",
                call(
                    po.add_policy,
                    "code",
                    "name",
                    "insurer",
                    "starts_on",
                    "ends_on",
                    "indemnity_bps",
                    "aggregate_limit_cents",
                    actor=True,
                    kw={"excess_cents": "excess_cents", "premium_cents": "premium_cents"},
                ),
                c.spec(
                    "code! name! insurer! starts-on! ends-on! indemnity-bps:int!",
                    "aggregate-limit-cents:int! excess-cents:int=0 premium-cents:int=0",
                ),
            ),
            "policy-list": (
                "credit insurance policies",
                call(po.list_policies, "status", "limit"),
                c.spec("status @limit"),
            ),
            "policy-status": (
                "activate, expire or cancel a policy",
                call(po.set_policy_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "limit-add": (
                "approve an insured limit for one customer",
                call(
                    po.add_limit,
                    "code",
                    "policy",
                    "customer",
                    "limit_cents",
                    "approved_on",
                    "expires_on",
                    actor=True,
                ),
                c.spec(
                    "code! policy! customer! limit-cents:int!",
                    "approved-on! expires-on!",
                ),
            ),
            "limit-list": (
                "insured limits by policy and customer",
                call(po.list_limits, "policy", "customer", "status", "limit"),
                c.spec("policy customer status @limit"),
            ),
            "limit-status": (
                "suspend, reinstate or withdraw an insured limit",
                call(po.set_limit_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "cover-check": (
                "insured share of an exposure (exit 1 when not fully covered)",
                call(
                    po.cover_check,
                    "customer",
                    "amount_cents",
                    "on",
                    negative_unless_key="fully_covered",
                ),
                c.spec("customer! amount-cents:int! on!"),
            ),
            "claim-file": (
                "file a claim against the customer's live insured limit",
                call(
                    cl.file_claim,
                    "code",
                    "customer",
                    "invoice",
                    "loss_cents",
                    "filed_on",
                    actor=True,
                ),
                c.spec("code! customer! invoice! loss-cents:int! filed-on!"),
            ),
            "claim-list": (
                "credit claims by status, customer and policy",
                call(cl.list_claims, "status", "customer", "policy", "limit"),
                c.spec("status customer policy @limit"),
            ),
            "claim-assess": (
                "assess a notified claim: eligible and covered amounts",
                call(cl.assess_claim, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "claim-decide": (
                "approve or reject an assessed claim (second person)",
                call(cl.decide_claim, "code", "decision", "on", actor=True),
                c.spec("=code decision! on!"),
            ),
            "claim-pay": (
                "record the insurer's payment on an approved claim",
                call(cl.pay_claim, "code", "paid_cents", "on", actor=True),
                c.spec("=code paid-cents:int! on!"),
            ),
            "claim-recovery": (
                "record a recovery, split insurer/house exactly",
                call(cl.record_recovery, "code", "amount_cents", "on", actor=True),
                c.spec("=code amount-cents:int! on!"),
            ),
            "claim-close": (
                "close a paid, rejected or withdrawn claim",
                call(cl.close_claim, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "batch-add": (
                "draft a factoring batch at advance and fee bps",
                call(
                    fa.add_batch,
                    "code",
                    "factor",
                    "recourse",
                    "advance_bps",
                    actor=True,
                    kw={"fee_bps": "fee_bps"},
                ),
                c.spec("code! factor! recourse! advance-bps:int! fee-bps:int=0"),
            ),
            "batch-line-add": (
                "add one receivable to a draft batch",
                call(
                    fa.add_line,
                    "batch",
                    "invoice",
                    "customer",
                    "face_cents",
                    "due_on",
                    actor=True,
                ),
                c.spec("batch! invoice! customer! face-cents:int! due-on!"),
            ),
            "batch-show": (
                "one factor batch with its lines",
                call(fa.get_batch, "code"),
                c.spec("=code"),
            ),
            "batch-list": (
                "factor batches",
                call(fa.list_batches, "status", "limit"),
                c.spec("status @limit"),
            ),
            "batch-fund": (
                "fund a batch: advance and fee apportioned to lines exactly",
                call(fa.fund_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "batch-collect": (
                "record cash collected against one batch line",
                call(
                    fa.record_collection,
                    "batch",
                    "invoice",
                    "amount_cents",
                    "on",
                    actor=True,
                ),
                c.spec("batch! invoice! amount-cents:int! on!"),
            ),
            "batch-settle": (
                "settle a funded batch (second person; exit 1 on repayment/loss)",
                _settle,
                c.spec("=code on!"),
            ),
            "batch-cancel": (
                "cancel a draft factor batch",
                call(fa.cancel_batch, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
        },
    )
    register_ops(group)
