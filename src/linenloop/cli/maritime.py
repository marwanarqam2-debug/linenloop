"""Maritime command group: ports, vessels, voyages, ship turnarounds.

Leaves are grouped by entity rather than split per verb: list leaves
take ``--code`` for one record's detail, status leaves take the
target status, and the turnaround advance leaf carries the whole
lifecycle. Exit 1 is the negative answer -- a turnaround detail
that is infeasible in its swap window. Money flags are decimal
strings parsed exactly to cents by the shared handler.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    maritime_calls,
    maritime_ports,
    maritime_routes,
    maritime_ship,
    maritime_turnaround_views,
    maritime_turnarounds,
    maritime_vessels,
    maritime_voyages,
)
from linenloop.cli import common as c
from linenloop.cli import maritime_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, call = c.required, c.integer, c.call_handler
LIMIT = c.LIMIT_ARG
po, ve, vo, sh, tu = (
    maritime_ports,
    maritime_vessels,
    maritime_voyages,
    maritime_ship,
    maritime_turnarounds,
)
ro, ca, tv = maritime_routes, maritime_calls, maritime_turnaround_views


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "maritime",
        "Maritime & transport: vessels, turnarounds, airline blankets, sleeper rail",
    )
    c.register_table(
        group,
        {
            "port-add": (
                "add a port (berths, daily laundry capacity, crews)",
                call(
                    po.add_port,
                    "code",
                    "name",
                    "country",
                    "berths",
                    "laundry_capacity_pieces_per_day",
                    "turnaround_crews",
                    actor=True,
                ),
                c.spec(
                    "code! name! country! berths:int!",
                    "laundry-capacity-pieces-per-day:int! turnaround-crews:int!",
                ),
            ),
            "port-list": (
                "ports, or one port detail with --code",
                call(po.list_ports, "code", "status", "limit"),
                c.spec("code status @limit"),
            ),
            "port-status": (
                "close or reopen a port",
                call(po.set_port_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "vessel-add": (
                "add a vessel (class, operator, home port, berths, crew)",
                call(
                    ve.add_vessel,
                    "code",
                    "name",
                    "vessel_class",
                    "operator",
                    "home_port",
                    "berths",
                    "crew",
                    "gross_tonnage",
                    actor=True,
                ),
                c.spec(
                    "code! name! vessel-class! operator! home-port! berths:int!",
                    "crew:int! gross-tonnage:int!",
                ),
            ),
            "vessel-list": (
                "vessels or routes (--kind), or one detail with --code",
                call(ro.list_fleet, "kind", "code", "status", "limit"),
                c.spec("kind code status @limit"),
            ),
            "vessel-status": (
                "lay up, reactivate or retire a vessel",
                call(ve.set_vessel_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "route-add": (
                "add a route, optionally with --legs PORT:dwell,PORT:dwell",
                call(
                    ro.add_route,
                    "code",
                    "name",
                    "origin_port",
                    "destination_port",
                    "distance_nm",
                    "typical_minutes",
                    "legs",
                    actor=True,
                ),
                c.spec(
                    "code! name! origin-port! destination-port! distance-nm:int!",
                    "typical-minutes:int! legs",
                ),
            ),
            "voyage-add": (
                "plan a voyage for a vessel over a date span",
                call(
                    vo.add_voyage,
                    "code",
                    "vessel",
                    "route",
                    "starts_on",
                    "ends_on",
                    actor=True,
                ),
                c.spec("code! vessel! route starts-on! ends-on!"),
            ),
            "voyage-list": (
                "voyages, or one voyage with its port calls (--code)",
                call(vo.list_voyages, "code", "vessel", "status", "limit"),
                c.spec("code vessel status @limit"),
            ),
            "voyage-status": (
                "sail, complete or cancel a voyage",
                call(vo.set_voyage_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "port-call-add": (
                "book a port call (window, purpose, passengers)",
                call(
                    ca.add_port_call,
                    "code",
                    "vessel",
                    "port",
                    "purpose",
                    "arrives_at",
                    "departs_at",
                    "passengers_disembark",
                    "passengers_embark",
                    "voyage",
                    "route",
                    actor=True,
                ),
                c.spec(
                    "code! vessel! port! purpose! arrives-at! departs-at!",
                    "passengers-disembark:int=0 passengers-embark:int=0 voyage route",
                ),
            ),
            "port-call-list": (
                "port calls, or one call with --code",
                call(ca.list_port_calls, "code", "vessel", "port", "status", "limit"),
                c.spec("code vessel port status @limit"),
            ),
            "port-call-status": (
                "confirm, berth, depart or cancel a port call",
                call(ca.set_port_call_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "ship-programme-add": (
                "define the ship linen programme for a vessel class",
                call(
                    sh.add_ship_programme,
                    "code",
                    "name",
                    "vessel_class",
                    "pieces_per_berth",
                    "crew_pieces_per_crew",
                    "par_sets",
                    "change_interval_days",
                    "unit_price",
                    "replacement",
                    actor=True,
                    money=("unit_price", "replacement"),
                ),
                c.spec(
                    "code! name! vessel-class! pieces-per-berth:int!",
                    "crew-pieces-per-crew:int! par-sets:int!",
                    "change-interval-days:int! unit-price! replacement!",
                ),
            ),
            "ship-programme-line-add": (
                "itemise one component of a programme's berth set",
                call(
                    sh.add_programme_line,
                    "programme",
                    "item_kind",
                    "pieces_per_set",
                    "weight_grams",
                    actor=True,
                ),
                c.spec("programme! item-kind! pieces-per-set:int! weight-grams:int!"),
            ),
            "ship-programme-list": (
                "ship programmes, or one detail (--code, --vessel requirement)",
                call(sh.list_ship_programmes, "code", "vessel", "status", "limit"),
                c.spec("code vessel status @limit"),
            ),
            "ship-programme-status": (
                "retire a ship programme",
                call(sh.set_ship_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "turnaround-plan": (
                "plan a turnaround swap window (exit 1 when infeasible)",
                call(
                    tu.plan_turnaround,
                    "code",
                    "port_call",
                    "programme",
                    "window_start",
                    "window_end",
                    "disembark_sets",
                    "embark_sets",
                    "crew_sets",
                    actor=True,
                    negative_key="negative",
                ),
                c.spec(
                    "code! port-call! programme! window-start! window-end!",
                    "disembark-sets:int! embark-sets:int! crew-sets:int!",
                ),
            ),
            "turnaround-list": (
                "turnarounds, or one detail with --code (exit 1 infeasible)",
                call(
                    tv.list_turnarounds,
                    "code",
                    "port",
                    "status",
                    "limit",
                    negative_key="negative",
                ),
                c.spec("code port status @limit"),
            ),
            "turnaround-advance": (
                "advance a turnaround (ready/in_progress/completed/cancelled)",
                call(
                    tu.advance_turnaround,
                    "code",
                    "status",
                    "delivered_pieces",
                    "collected_pieces",
                    "on",
                    "note",
                    actor=True,
                ),
                (
                    "code",
                    req("--status"),
                    ("--delivered-pieces", {"type": int}),
                    ("--collected-pieces", {"type": int}),
                    "--on",
                    "--note",
                ),
            ),
        },
    )
    maritime_ops.register_ops(group)
