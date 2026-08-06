"""Bid-desk command group: library, pipeline, usage.

Money is entered as decimal amounts and stored as integer cents;
ratios and probabilities are basis points. Dates decisions depend
on are explicit flags; nothing reads the clock. Exit 1 is the
negative answer: expiring blocks found, a scorecard recommending
no_bid, a lost review, deadline risks, an overview not ready.
Scorecards, competitors, checklists, reviews, lessons, reports
and the overview live in :mod:`linenloop.cli.biddesk_ops`, sharing
this group. Approval, decision and submission are second-person
acts, so the actor flag matters on those leaves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import biddesk_blocks, biddesk_library, biddesk_opportunities
from linenloop.cli import common as c
from linenloop.cli.biddesk_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
bl, lb, op = biddesk_blocks, biddesk_library, biddesk_opportunities


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "bid-desk",
        "tender library, bid/no-bid scoring and win/loss analysis",
    )
    c.register_table(
        group,
        {
            "block-add": (
                "catalogue a reusable tender answer block",
                call(
                    bl.add_block,
                    "code",
                    "title",
                    "category",
                    "owner",
                    actor=True,
                    kw={"sector_name": "sector"},
                ),
                c.spec("code! title! category! owner! sector:default=all"),
            ),
            "block-list": (
                "library blocks by status, category and sector",
                call(bl.list_blocks, "status", "category", "sector", "limit"),
                c.spec("status category sector @limit"),
            ),
            "block-show": (
                "one block with its versions and usage count",
                call(bl.block_detail, "code"),
                c.spec("=code"),
            ),
            "block-status": (
                "retire a block, or reinstate it to draft",
                call(bl.set_block_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "block-expiring": (
                "approved blocks due review or expiry (exit 1 when any)",
                call(bl.expiring_blocks, "as_of", "within_days", negative_rows=True),
                c.spec("as-of! within-days:int=60"),
            ),
            "version-add": (
                "draft the next version of a block's answer text",
                call(
                    lb.add_version,
                    "code",
                    "block",
                    "body",
                    "review_on",
                    "expires_on",
                    actor=True,
                ),
                c.spec("code! block! body! review-on! expires-on!"),
            ),
            "version-list": (
                "block versions by block and status",
                call(lb.list_versions, "block", "status", "limit"),
                c.spec("block status @limit"),
            ),
            "version-approve": (
                "approve a version (second person, unexpired, superseding)",
                call(lb.approve_version, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "version-reject": (
                "reject a draft version (second person, reasoned)",
                call(lb.reject_version, "code", "reason", actor=True),
                c.spec("=code reason!"),
            ),
            "usage-record": (
                "record approved text used in an opportunity section",
                call(
                    lb.record_usage,
                    "version",
                    "opportunity",
                    "section",
                    "on",
                    actor=True,
                ),
                c.spec("version! opportunity! section! on!"),
            ),
            "usage-list": (
                "library usage by block and opportunity",
                call(lb.list_usage, "block", "opportunity", "limit"),
                c.spec("block opportunity @limit"),
            ),
            "opp-add": (
                "spot a tender opportunity for the pipeline",
                call(
                    op.add_opportunity,
                    "code",
                    "title",
                    "buyer",
                    "sector",
                    "estimated_value",
                    "contract_months",
                    "deadline_on",
                    "discovered_on",
                    "owner",
                    "win_probability_bps",
                    actor=True,
                    money=("estimated_value",),
                    kw={"incumbent": "incumbent"},
                ),
                c.spec(
                    "code! title! buyer! sector! estimated-value!",
                    "contract-months:int! deadline-on! discovered-on!",
                    "owner! win-probability-bps:int! incumbent:default=",
                ),
            ),
            "opp-list": (
                "opportunities by stage, sector and owner",
                call(op.list_opportunities, "status", "sector", "owner", "limit"),
                c.spec("status sector owner @limit"),
            ),
            "opp-show": (
                "one opportunity with scorecards, checklists and review",
                call(op.opportunity_detail, "code", kw={"as_of": "as_of"}),
                c.spec("=code as-of:default="),
            ),
            "opp-move": (
                "move an opportunity one pipeline stage (guarded)",
                call(
                    op.move_opportunity,
                    "code",
                    "stage",
                    actor=True,
                    kw={"win_probability_bps": "win_probability_bps"},
                ),
                c.spec("=code stage! win-probability-bps:int"),
            ),
        },
    )
    register_ops(group)
