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
                (
                    req("--code"),
                    req("--name"),
                    req("--kind"),
                    int_arg("--capacity"),
                    int_arg("--loading-bays", 1),
                    c.defaulted("--late-fee", "0"),
                    c.defaulted("--address", ""),
                ),
            ),
            "venue-list": (
                "event and leisure venues",
                call_handler(vn.list_venues, "kind", "status", "limit"),
                ("--kind", "--status", LIMIT),
            ),
            "venue-show": (
                "one venue",
                call_handler(vn.get_venue, "code"),
                ("code",),
            ),
            "venue-status": (
                "suspend, reactivate or close a venue",
                call_handler(vn.set_venue_status, "code", "status", actor=True),
                ("code", req("--status")),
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
                (
                    req("--code"),
                    req("--venue"),
                    req("--kind"),
                    req("--starts-at"),
                    req("--ends-at"),
                    req("--reason"),
                ),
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
                (req("--venue"), req("--period-start"), req("--period-end")),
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
                (
                    req("--code"),
                    req("--name"),
                    req("--venue-kinds"),
                    int_arg("--min-attendance", 1),
                    int_arg("--deposit-buffer-bps", 0),
                ),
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
                (
                    req("--package"),
                    req("--item"),
                    int_arg("--qty-per-100"),
                    req("--unit-rental"),
                    req("--unit-deposit"),
                ),
            ),
            "package-show": (
                "one package with its lines",
                call_handler(pk.get_package, "code"),
                ("code",),
            ),
            "package-quote": (
                "price a package at an attendance (exact cents)",
                call_handler(pk.quote_package, "code", "attendance", "venue_kind"),
                ("code", int_arg("--attendance"), c.defaulted("--venue-kind", "")),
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
                (
                    req("--code"),
                    req("--venue"),
                    req("--customer"),
                    req("--package"),
                    req("--title"),
                    req("--starts-at"),
                    req("--ends-at"),
                    int_arg("--attendance"),
                ),
            ),
            "booking-list": (
                "event bookings",
                call_handler(bk.list_bookings, "venue", "status", "limit"),
                ("--venue", "--status", LIMIT),
            ),
            "booking-show": (
                "one booking with lines, totals and deposit shortfall",
                call_handler(bk.get_booking, "code"),
                ("code",),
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
                (
                    "code",
                    req("--status"),
                    c.defaulted("--on", ""),
                    c.defaulted("--reason", ""),
                ),
            ),
            "booking-conflicts": (
                "live bookings/holds overlapping a booking (exit 1 if any)",
                call_handler(bk.schedule_conflicts, "code", negative_key="has_conflicts"),
                ("code",),
            ),
        },
    )
    events_ops.register_ops(group)
