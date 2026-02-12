"""Leisure & sport command group: venues, fixtures, gyms, members.

Money flags are integer cents (``--monthly-fee-cents``), rates
basis points (``--towels-per-attendee-bps``), because a demand
forecast must be reproducible exactly from the command line.
Exit 1 is the negative answer: a towel count over its loss
limit, a late turnaround delivery, a peak plan short of stock,
an overview that is not ready. Dates and moments decisions
depend on are explicit flags; nothing reads the clock. Towel
programmes, spa linen, turnaround, charges, passes, peak plans
and the overview live in :mod:`linenloop.cli.leisure_ops`,
sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    leisure_fixtures,
    leisure_gyms,
    leisure_memberships,
    leisure_venues,
)
from linenloop.cli import common as c
from linenloop.cli.leisure_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
vn, fx, gy, mb = leisure_venues, leisure_fixtures, leisure_gyms, leisure_memberships


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "leisure",
        "leisure and sport: stadiums, gyms, spa towel programmes",
    )
    c.register_table(
        group,
        {
            "venue-add": (
                "register a stadium, arena, gym, spa or leisure centre",
                call(
                    vn.add_venue,
                    "code",
                    "name",
                    "kind",
                    "capacity",
                    actor=True,
                    kw={
                        "city": "city",
                        "hospitality_capacity": "hospitality_capacity",
                        "changing_rooms": "changing_rooms",
                    },
                ),
                c.spec(
                    "code! name! kind! capacity:int!",
                    "city:default= hospitality-capacity:int=0 changing-rooms:int=0",
                ),
            ),
            "venue-list": (
                "venues by kind and status",
                call(vn.list_venues, "kind", "status", "limit"),
                c.spec("kind status @limit"),
            ),
            "venue-status": (
                "refurbish, reopen or close a venue (no open fixtures)",
                call(vn.set_venue_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "zone-add": (
                "apportion venue capacity to a named zone",
                call(
                    vn.add_zone,
                    "venue",
                    "name",
                    "capacity",
                    actor=True,
                    kw={"towel_points": "towel_points"},
                ),
                c.spec("venue! name! capacity:int! towel-points:int=0"),
            ),
            "fixture-add": (
                "schedule a fixture; demand is crowd times towel rate",
                call(
                    fx.add_fixture,
                    "code",
                    "venue",
                    "name",
                    "starts_at",
                    "ends_at",
                    actor=True,
                    kw={
                        "expected_attendance": "expected_attendance",
                        "fixture_kind": "kind",
                        "towels_per_attendee_bps": "towels_per_attendee_bps",
                    },
                ),
                c.spec(
                    "code! venue! name! starts-at! ends-at!",
                    "expected-attendance:int=0 kind:default=match",
                    "towels-per-attendee-bps:int=0",
                ),
            ),
            "fixture-list": (
                "fixtures by venue and status, with demand and fill",
                call(fx.list_fixtures, "venue", "status", "limit"),
                c.spec("venue status @limit"),
            ),
            "fixture-status": (
                "confirm, postpone, reschedule or cancel a fixture",
                call(fx.set_fixture_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "fixture-complete": (
                "complete a fixture with its actual attendance",
                call(fx.complete_fixture, "code", "actual_attendance", actor=True),
                c.spec("=code actual-attendance:int!"),
            ),
            "fixture-demand": (
                "per-venue crowds and towel demand in a period",
                call(fx.fixture_demand, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "chain-add": (
                "register a gym chain",
                call(gy.add_chain, "code", "name", actor=True, kw={"region": "region"}),
                c.spec("code! name! region:default="),
            ),
            "site-add": (
                "add a gym site to a chain",
                call(
                    gy.add_site,
                    "code",
                    "chain",
                    "name",
                    "member_capacity",
                    actor=True,
                    kw={"city": "city", "towel_points": "towel_points"},
                ),
                c.spec(
                    "code! chain! name! member-capacity:int!",
                    "city:default= towel-points:int=0",
                ),
            ),
            "site-list": (
                "gym sites with members, fees and utilisation",
                call(gy.list_sites, "chain", "status", "limit"),
                c.spec("chain status @limit"),
            ),
            "tier-add": (
                "add a membership tier with its towel allowance",
                call(
                    mb.add_tier,
                    "code",
                    "chain",
                    "name",
                    "monthly_fee_cents",
                    actor=True,
                    kw={
                        "towel_allowance": "towel_allowance",
                        "guest_passes": "guest_passes",
                        "freeze_days": "freeze_days",
                    },
                ),
                c.spec(
                    "code! chain! name! monthly-fee-cents:int!",
                    "towel-allowance:int=0 guest-passes:int=0 freeze-days:int=0",
                ),
            ),
            "member-add": (
                "sell a membership at a site on one of its chain's tiers",
                call(
                    mb.add_membership,
                    "code",
                    "site",
                    "tier",
                    "member_ref",
                    "started_on",
                    actor=True,
                    kw={"ends_on": "ends_on"},
                ),
                c.spec(
                    "code! site! tier! member-ref! started-on! ends-on:default=",
                ),
            ),
            "member-list": (
                "memberships by site and status",
                call(mb.list_memberships, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "member-status": (
                "freeze, reactivate, cancel or expire a membership",
                call(mb.set_membership_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
        },
    )
    register_ops(group)
