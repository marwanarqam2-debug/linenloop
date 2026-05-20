"""Stay command group: properties, units, packs, seasons, bookings.

Money is entered as decimal strings and parsed exactly to
integer cents; ratios are basis points. Dates decisions depend
on are explicit flags; nothing reads the clock. Pack activation
is a second-person act, so the actor flag matters on that leaf.
Changeovers, term contracts, claims, charge runs, peak plans
and reporting live in :mod:`linenloop.cli.stay_ops`, sharing
this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import stay_bookings, stay_packs, stay_properties, stay_seasons
from linenloop.cli import common as c
from linenloop.cli.stay_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pr, pk, se, bk = stay_properties, stay_packs, stay_seasons, stay_bookings


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "stay",
        "serviced apartments, holiday parks and student halls: units,"
        " packs, bookings, changeovers and charges",
    )
    c.register_table(
        group,
        {
            "property-add": (
                "register a serviced apartment block, holiday park or student hall",
                call(
                    pr.add_property,
                    "code",
                    "name",
                    "kind",
                    "customer",
                    actor=True,
                    kw={"checkin_time": "checkin", "checkout_time": "checkout"},
                ),
                c.spec(
                    "code! name! kind! customer!",
                    "checkin:default=15:00 checkout:default=10:00",
                ),
            ),
            "property-list": (
                "stay properties by status and kind",
                call(pr.list_properties, "status", "kind", "limit"),
                c.spec("status kind @limit"),
            ),
            "property-show": (
                "one property with unit, capacity and occupancy facts",
                call(pr.property_detail, "code"),
                c.spec("=code"),
            ),
            "property-status": (
                "pause, resume or retire a stay property",
                call(pr.set_property_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "unit-add": (
                "add an apartment, lodge, pitch or student room to a property",
                call(
                    pr.add_unit,
                    "code",
                    "property",
                    "name",
                    "unit_kind",
                    "sleeps",
                    actor=True,
                    kw={
                        "bedrooms": "bedrooms",
                        "bathrooms": "bathrooms",
                        "floor_label": "floor",
                        "accessible": "accessible",
                    },
                ),
                c.spec(
                    "code! property! name! unit-kind! sleeps:int!",
                    "bedrooms:int=0 bathrooms:int=1 floor:default=",
                    "accessible:flag",
                ),
            ),
            "unit-list": (
                "stay units by property and status",
                call(pr.list_units, "property", "status", "limit"),
                c.spec("property status @limit"),
            ),
            "unit-status": (
                "send a unit to maintenance, return or retire it",
                call(pr.set_unit_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "pack-add": (
                "draft a linen pack priced per set at an exact par",
                call(
                    pk.add_pack,
                    "code",
                    "name",
                    "price",
                    actor=True,
                    money=("price",),
                    kw={"unit_kind": "unit_kind", "par_sets": "par_sets"},
                ),
                c.spec(
                    "code! name! price! unit-kind:default=any par-sets:int=1",
                ),
            ),
            "pack-line-add": (
                "add a catalogue item to a draft pack",
                call(pk.add_pack_line, "pack", "item", "qty", actor=True),
                c.spec("pack! item! qty:int!"),
            ),
            "pack-list": (
                "linen packs by status and unit kind",
                call(pk.list_packs, "status", "unit_kind", "limit"),
                c.spec("status unit-kind @limit"),
            ),
            "pack-show": (
                "one pack with lines, pieces and replacement value",
                call(pk.pack_detail, "code"),
                c.spec("=code"),
            ),
            "pack-status": (
                "activate a pack (second person, dated) or retire it",
                call(pk.set_pack_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "season-add": (
                "declare a property season with its peak uplift in bps",
                call(
                    se.add_season,
                    "code",
                    "property",
                    "name",
                    "opens",
                    "closes",
                    actor=True,
                    kw={"peak_bps": "peak_bps"},
                ),
                c.spec("code! property! name! opens! closes! peak-bps:int=0"),
            ),
            "season-list": (
                "seasons by property and status",
                call(se.list_seasons, "property", "status", "limit"),
                c.spec("property status @limit"),
            ),
            "season-status": (
                "open, close or cancel a season",
                call(se.set_season_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "booking-add": (
                "reserve an apartment or park unit for a party",
                call(
                    bk.add_booking,
                    "code",
                    "unit",
                    "guest",
                    "party",
                    "arrives",
                    "departs",
                    actor=True,
                    kw={"channel": "channel"},
                ),
                c.spec(
                    "code! unit! guest! party:int! arrives! departs!",
                    "channel:default=direct",
                ),
            ),
            "booking-list": (
                "bookings by unit and status",
                call(bk.list_bookings, "unit", "status", "limit"),
                c.spec("unit status @limit"),
            ),
            "booking-show": (
                "one booking with nights and guest nights",
                call(bk.booking_detail, "code"),
                c.spec("=code"),
            ),
            "booking-status": (
                "check in, check out, cancel or no-show a booking",
                call(
                    bk.set_booking_status,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on"},
                ),
                c.spec("=code status! on:default="),
            ),
        },
    )
    register_ops(group)
