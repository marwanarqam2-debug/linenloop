"""Attire command group: catalogue, members, seasons, bookings.

Money is entered as decimal amounts and stored as integer cents;
discounts, deposit shares and peak uplift are basis points. Dates
decisions depend on are explicit flags; nothing reads the clock.
Exit 1 is the negative answer: a quote is never negative, but a
cleaning queue with work in it, late returns and an overview that
is not ready are, in :mod:`linenloop.cli.attire_ops`, which shares
this group for deposits, damage, fittings, alterations, cleaning,
reports and the overview. Damage approval above the threshold is
a second-person act, so the actor flag matters there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    attire_bookings,
    attire_ensembles,
    attire_garments,
    attire_lifecycle,
    attire_members,
    attire_seasons,
)
from linenloop.cli import common as c
from linenloop.cli.attire_ops import register_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
gm, en, mb = attire_garments, attire_ensembles, attire_members
se, bk, lc = attire_seasons, attire_bookings, attire_lifecycle


def _piece_add(db: Database, a: Args) -> Result:
    result = en.add_piece(
        db, c.actor_from(a), a.ensemble, a.garment, a.role, required=not a.optional
    )
    return result, 0


def _quote(db: Database, a: Args) -> Result:
    result = se.quote_hire(
        db,
        a.starts_on,
        a.ends_on,
        garment_code=a.garment or "",
        ensemble_code=a.ensemble or "",
        member_code=a.member or "",
        credits_requested_cents=(parse_cents(a.credits, "credits requested") if a.credits else 0),
    )
    return result, 0


def _booking_add(db: Database, a: Args) -> Result:
    result = bk.add_booking(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.starts_on,
        a.ends_on,
        garment_code=a.garment or "",
        ensemble_code=a.ensemble or "",
        member_code=a.member or "",
        credits_requested_cents=(parse_cents(a.credits, "credits requested") if a.credits else 0),
    )
    return result, 0


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "attire", "fashion rental, costume hire and fitting")
    c.register_table(
        group,
        {
            "garment-add": (
                "catalogue one hire garment with size and condition",
                call(
                    gm.add_garment,
                    "code",
                    "name",
                    "category",
                    "size_label",
                    "daily_rate",
                    "replacement",
                    "acquired_on",
                    actor=True,
                    money=("daily_rate", "replacement"),
                    kw={
                        "colour": "colour",
                        "condition_grade": "condition",
                        "deposit_bps": "deposit_bps",
                        "cleaning_buffer_days": "buffer_days",
                    },
                ),
                c.spec(
                    "code! name! category! size-label! daily-rate!",
                    "replacement! acquired-on! colour:default=",
                    "condition:default=excellent deposit-bps:int=5000",
                    "buffer-days:int=1",
                ),
            ),
            "garment-list": (
                "garments by status, category and size",
                call(gm.list_garments, "status", "category", "size_label", "limit"),
                c.spec("status category size-label @limit"),
            ),
            "garment-show": (
                "one garment with hire history and revenue",
                call(gm.garment_detail, "code"),
                c.spec("=code"),
            ),
            "garment-status": (
                "send a garment to repair, back to the rail, or retire it",
                call(gm.set_garment_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "ensemble-add": (
                "open a draft costume ensemble priced as a set",
                call(
                    en.add_ensemble,
                    "code",
                    "name",
                    "category",
                    "daily_rate",
                    actor=True,
                    money=("daily_rate",),
                    kw={"deposit_bps": "deposit_bps"},
                ),
                c.spec("code! name! category! daily-rate! deposit-bps:int=5000"),
            ),
            "ensemble-piece": (
                "bind a garment into a draft ensemble under a role",
                _piece_add,
                c.spec("ensemble! garment! role! optional:flag"),
            ),
            "ensemble-activate": (
                "activate, retire or reopen an ensemble",
                call(en.set_ensemble_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "ensemble-show": (
                "one ensemble with pieces, completeness and replacement",
                call(en.ensemble_detail, "code"),
                c.spec("=code"),
            ),
            "member-add": (
                "join a member at a tier with opening credits",
                call(
                    mb.add_member,
                    "code",
                    "name",
                    "tier",
                    "joined_on",
                    "expires_on",
                    actor=True,
                ),
                c.spec("code! name! tier! joined-on! expires-on!"),
            ),
            "member-show": (
                "one member with credits, bookings and expiry",
                call(mb.member_detail, "code", kw={"as_of": "as_of"}),
                c.spec("=code as-of:default="),
            ),
            "member-credits": (
                "grant rental credits with a stated reason",
                call(mb.add_credits, "code", "amount", "reason", actor=True, money=("amount",)),
                c.spec("=code amount! reason!"),
            ),
            "member-tier": (
                "move a member to another tier for future bookings",
                call(mb.set_member_tier, "code", "tier", actor=True),
                c.spec("=code tier!"),
            ),
            "season-add": (
                "declare a guarded peak-season pricing window",
                call(
                    se.add_season,
                    "code",
                    "name",
                    "starts_on",
                    "ends_on",
                    "uplift_bps",
                    actor=True,
                    kw={"category_name": "category"},
                ),
                c.spec(
                    "code! name! starts-on! ends-on! uplift-bps:int!",
                    "category:default=all",
                ),
            ),
            "quote": (
                "price a garment or ensemble hire exactly, writing nothing",
                _quote,
                c.spec(
                    "starts-on! ends-on! garment:default= ensemble:default=",
                    "member:default= credits:default=",
                ),
            ),
            "booking-add": (
                "reserve a garment or ensemble at the quoted price",
                _booking_add,
                c.spec(
                    "code! customer! starts-on! ends-on!",
                    "garment:default= ensemble:default=",
                    "member:default= credits:default=",
                ),
            ),
            "booking-list": (
                "bookings by status and customer",
                call(bk.list_bookings, "status", "customer", "limit"),
                c.spec("status customer @limit"),
            ),
            "booking-show": (
                "one booking with deposit totals, damage and cleaning",
                call(bk.booking_detail, "code"),
                c.spec("=code"),
            ),
            "booking-confirm": (
                "confirm a reservation once its deposit is held",
                call(lc.confirm_booking, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "booking-cancel": (
                "cancel before dispatch, refunding credits and deposit",
                call(lc.cancel_booking, "code", "on", "reason", actor=True),
                c.spec("=code on! reason!"),
            ),
            "booking-dispatch": (
                "hand over a complete, on-rail hire inside its dates",
                call(lc.dispatch_booking, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "booking-return": (
                "take a hire back, stamp lateness, queue cleaning",
                call(lc.return_booking, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
        },
    )
    register_ops(group)
