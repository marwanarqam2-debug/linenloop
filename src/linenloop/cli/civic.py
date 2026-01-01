"""Civic command group: frameworks, call-offs, housing, procurement.

Money flags are integer cents and every ratio, score and weight is
basis points, named so (``--ceiling-cents``, ``--price-weight-bps``),
because a public ceiling and a bid score must be reproducible to
the cent and the basis point from the command line. Dates decisions
depend on are explicit flags; nothing reads the clock. Service
credits, disclosure packs, budget years and the overview live in
:mod:`linenloop.cli.civic_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    civic_calloffs,
    civic_frameworks,
    civic_housing,
    civic_procurement,
    civic_voids,
)
from linenloop.cli import common as c
from linenloop.cli.civic_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
fw, co, hs, pr = civic_frameworks, civic_calloffs, civic_housing, civic_procurement
vd = civic_voids


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "civic",
        "public sector: frameworks, call-offs, housing, procurement, credits",
    )
    c.register_table(
        group,
        {
            "framework-add": (
                "draft a council/municipal framework agreement with a ceiling",
                call(
                    fw.add_framework,
                    "code",
                    "name",
                    "authority",
                    "authority_kind",
                    "starts_on",
                    "ends_on",
                    "ceiling_cents",
                    actor=True,
                ),
                c.spec(
                    "code! name! authority! authority-kind! starts-on! ends-on!",
                    "ceiling-cents:int!",
                ),
            ),
            "framework-list": (
                "framework agreements with committed headroom",
                call(fw.list_frameworks, "status", "authority", "limit"),
                c.spec("status authority @limit"),
            ),
            "framework-status": (
                "activate, suspend, expire or cancel a framework",
                call(fw.set_framework_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "calloff-add": (
                "draft a call-off against a framework, inside its term",
                call(
                    co.add_calloff,
                    "code",
                    "framework",
                    "title",
                    "service_kind",
                    "starts_on",
                    "ends_on",
                    "value_cents",
                    actor=True,
                    kw={"budget_code": "budget"},
                ),
                c.spec(
                    "code! framework! title! service-kind! starts-on! ends-on!",
                    "value-cents:int! budget",
                ),
            ),
            "calloff-line-add": (
                "price one line of a draft call-off (quantity x unit price)",
                call(
                    co.add_calloff_line,
                    "calloff",
                    "item",
                    "quantity",
                    "unit_price_cents",
                    actor=True,
                    kw={"description": "description"},
                ),
                c.spec("calloff! item! quantity:int! unit-price-cents:int! description"),
            ),
            "calloff-show": (
                "one call-off with its priced lines and delivery progress",
                call(co.get_calloff, "code"),
                c.spec("=code"),
            ),
            "calloff-list": (
                "call-offs by framework and status",
                call(co.list_calloffs, "framework", "status", "limit"),
                c.spec("framework status @limit"),
            ),
            "calloff-move": (
                "activate (commits ceiling), deliver, complete or cancel",
                call(
                    co.move_calloff,
                    "code",
                    "kind",
                    actor=True,
                    kw={"amount_cents": "amount_cents", "on": "on"},
                ),
                c.spec("=code kind! amount-cents:int=0 on"),
            ),
            "programme-add": (
                "draft a social housing linen programme with unit prices",
                call(
                    hs.add_programme,
                    "code",
                    "name",
                    "landlord",
                    "starts_on",
                    "ends_on",
                    "homes",
                    actor=True,
                    kw={
                        "pack_unit_cents": "pack_unit_cents",
                        "void_unit_cents": "void_unit_cents",
                        "framework_code": "framework",
                    },
                ),
                c.spec(
                    "code! name! landlord! starts-on! ends-on! homes:int!",
                    "pack-unit-cents:int=0 void-unit-cents:int=0 framework",
                ),
            ),
            "programme-show": (
                "one housing programme with its voids and tenancy packs",
                call(hs.get_programme, "code"),
                c.spec("=code"),
            ),
            "programme-status": (
                "activate, complete or cancel a housing programme",
                call(hs.set_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "void-add": (
                "notify a void property under an active programme",
                call(
                    vd.add_void,
                    "code",
                    "programme",
                    "property",
                    "void_on",
                    actor=True,
                ),
                c.spec("code! programme! property! void-on!"),
            ),
            "void-move": (
                "start, ready (charges, turnaround), relet or cancel a void",
                call(vd.move_void, "code", "kind", "on", actor=True),
                c.spec("=code kind! on!"),
            ),
            "pack-issue": (
                "issue a tenancy linen pack at the programme unit price",
                call(
                    vd.issue_pack,
                    "code",
                    "programme",
                    "property",
                    "tenancy",
                    "issued_on",
                    "items",
                    actor=True,
                ),
                c.spec("code! programme! property! tenancy! issued-on! items:int!"),
            ),
            "pack-move": (
                "return a pack with a refund share, or write off (second person)",
                call(
                    vd.move_pack,
                    "code",
                    "kind",
                    "on",
                    actor=True,
                    kw={"refund_bps": "refund_bps"},
                ),
                c.spec("=code kind! on! refund-bps:int=0"),
            ),
            "lot-add": (
                "draft a procurement lot: weights in bps summing to 10000",
                call(
                    pr.add_lot,
                    "code",
                    "name",
                    "authority",
                    "category",
                    "estimated_cents",
                    "price_weight_bps",
                    "closes_on",
                    actor=True,
                    kw={
                        "quality_weight_bps": "quality_weight_bps",
                        "social_weight_bps": "social_weight_bps",
                        "framework_code": "framework",
                    },
                ),
                c.spec(
                    "code! name! authority! category! estimated-cents:int!",
                    "price-weight-bps:int! closes-on!",
                    "quality-weight-bps:int=0 social-weight-bps:int=0 framework",
                ),
            ),
            "lot-show": (
                "one procurement lot with its bids, scores and ranks",
                call(pr.get_lot, "code"),
                c.spec("=code"),
            ),
            "lot-move": (
                "open, evaluate (weighted scoring) or cancel a lot",
                call(pr.move_lot, "code", "kind", actor=True, kw={"on": "on"}),
                c.spec("=code kind! on"),
            ),
            "bid-add": (
                "record a bid on an open lot: price plus quality/social bps",
                call(
                    pr.add_bid,
                    "code",
                    "lot",
                    "bidder",
                    "bidder_name",
                    "price_cents",
                    "submitted_on",
                    actor=True,
                    kw={"quality_bps": "quality_bps", "social_bps": "social_bps"},
                ),
                c.spec(
                    "code! lot! bidder! bidder-name! price-cents:int! submitted-on!",
                    "quality-bps:int=0 social-bps:int=0",
                ),
            ),
            "bid-move": (
                "mark a bid compliant, non_compliant or withdrawn",
                call(pr.move_bid, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "lot-award": (
                "award to the top-ranked compliant bid (second person)",
                call(pr.award_lot, "code", "bid", "on", actor=True),
                c.spec("=code bid! on!"),
            ),
        },
    )
    register_ops(group)
