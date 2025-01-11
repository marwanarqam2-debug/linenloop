"""Events command group: venues, packages, bookings.

Public events and leisure venues -- festival sites, stadiums,
gyms, spas -- distinct from hospitality banqueting. Money enters
as decimal strings and is parsed to exact cents by the shared
``call_handler``; schedules are local ``YYYY-MM-DDTHH:MM`` moments.
Exit 1 is the negative answer: a venue calendar or a booking
schedule carrying conflicts. Deposit, window, count, towel and
settlement leaves live in :mod:`linenloop.cli.events_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import events_bookings, events_packages, events_venues
from linenloop.cli import common as c
from linenloop.cli import events_ops
from linenloop.cli.common import call_handler

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG
vn, pk, bk = events_venues, events_packages, events_bookings


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "events",
        "events and leisure: venues, packages, bookings, deposits, windows, settlement",
    )
    c.register_table(
        group,
        {
            "venue-add": (
                "register a festival site, stadium, gym, spa or other venue",
                call_handler(
                    vn.add_venue,
                    "code",
                    "name",
                    "kind",
                    "capacity",
                    "loading_bays",
                    "late_fee",
                    "address",
                    actor=True,
                    money=(("late_fee", "late fee per hour"),),
                ),
                c.spec(
                    "code! name! kind! capacity:int! loading-bays:int=1",
                    "late-fee:default=0 address:default=",
                ),
            ),
            "venue-list": (
                "event and leisure venues",
                call_handler(vn.list_venues, "kind", "status", "limit"),
                c.spec("kind status @limit"),
            ),
            "venue-show": (
                "one venue",
                call_handler(vn.get_venue, "code"),
                c.spec("=code"),
            ),
            "venue-status": (
                "suspend, reactivate or close a venue",
                call_handler(vn.set_venue_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "venue-hold-add": (
                "block a venue span (maintenance, exclusive use, closure)",
                call_handler(
                    vn.add_venue_hold,
                    "code",
                    "venue",
                    "kind",
                    "starts_at",
                    "ends_at",
                    "reason",
                    actor=True,
                ),
                c.spec("code! venue! kind! starts-at! ends-at! reason!"),
            ),
            "venue-calendar": (
                "venue bookings and holds in a period (exit 1 on conflicts)",
                call_handler(
                    vn.venue_calendar,
                    "venue",
                    "period_start",
                    "period_end",
                    negative_key="has_conflicts",
                ),
                c.spec("venue! period-start! period-end!"),
            ),
            "package-add": (
                "define a linen package for named venue kinds",
                call_handler(
                    pk.add_package,
                    "code",
                    "name",
                    "venue_kinds",
                    "min_attendance",
                    "deposit_buffer_bps",
                    actor=True,
                ),
                c.spec("code! name! venue-kinds! min-attendance:int=1", "deposit-buffer-bps:int=0"),
            ),
            "package-line-add": (
                "add a per-100-attendees line to a package",
                call_handler(
                    pk.add_package_line,
                    "package",
                    "item",
                    "qty_per_100",
                    "unit_rental",
                    "unit_deposit",
                    actor=True,
                    money=(
                        ("unit_rental", "unit rental"),
                        ("unit_deposit", "unit deposit"),
                    ),
                ),
                c.spec("package! item! qty-per-100:int! unit-rental! unit-deposit!"),
            ),
            "package-show": (
                "one package with its lines",
                call_handler(pk.get_package, "code"),
                c.spec("=code"),
            ),
            "package-quote": (
                "price a package at an attendance (exact cents)",
                call_handler(pk.quote_package, "code", "attendance", "venue_kind"),
                c.spec("=code attendance:int! venue-kind:default="),
            ),
            "booking-add": (
                "draft an event booking, snapshotting its package",
                call_handler(
                    bk.add_booking,
                    "code",
                    "venue",
                    "customer",
                    "package",
                    "title",
                    "starts_at",
                    "ends_at",
                    "attendance",
                    actor=True,
                ),
                c.spec(
                    "code! venue! customer! package! title! starts-at! ends-at!", "attendance:int!"
                ),
            ),
            "booking-list": (
                "event bookings",
                call_handler(bk.list_bookings, "venue", "status", "limit"),
                c.spec("venue status @limit"),
            ),
            "booking-show": (
                "one booking with lines, totals and deposit shortfall",
                call_handler(bk.get_booking, "code"),
                c.spec("=code"),
            ),
            "booking-status": (
                "confirm, deliver, start, collect or cancel a booking",
                call_handler(
                    bk.set_booking_status,
                    "code",
                    "status",
                    "on",
                    "reason",
                    actor=True,
                ),
                c.spec("=code status! on:default= reason:default="),
            ),
            "booking-conflicts": (
                "live bookings/holds overlapping a booking (exit 1 if any)",
                call_handler(bk.schedule_conflicts, "code", negative_key="has_conflicts"),
                c.spec("=code"),
            ),
        },
    )
    events_ops.register_ops(group)
