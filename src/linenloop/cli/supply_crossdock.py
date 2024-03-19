"""Cross-dock leaves for the supply-chain group.

Exit-1 negative: ``crossdock-dwell`` with an open breach.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import crossdock, crossdock_flow, crossdock_reports, crossdock_sortation
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _lane_add(db: Database, a: Args) -> Result:
    return crossdock.add_lane(
        db,
        c.actor_from(a),
        a.code,
        a.plant,
        a.name,
        a.inbound_door,
        a.outbound_door,
        a.max_pallets,
        a.target_dwell_minutes,
    ), 0


def _shipment_create(db: Database, a: Args) -> Result:
    return crossdock.create_shipment(
        db,
        c.actor_from(a),
        a.code,
        a.lane,
        a.source_kind,
        a.destination_kind,
        a.expected_at,
        a.pallets,
        a.weight_grams,
        supplier_code=a.supplier,
        customer_code=a.customer,
        transfer_code=a.transfer,
        appointment_code=a.appointment,
        destination_customer_code=a.destination_customer,
        destination_plant_code=a.destination_plant,
        route_code=a.route,
    ), 0


def _dwell(db: Database, a: Args) -> Result:
    report = crossdock_reports.dwell_report(db, a.as_of, a.lane)
    return report, 1 if report["open_breaches"] else 0


def register_crossdock(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "lane-add": (
                "add a cross-dock lane",
                _lane_add,
                (
                    req("--code"),
                    req("--plant"),
                    req("--name"),
                    req("--inbound-door"),
                    req("--outbound-door"),
                    int_arg("--max-pallets"),
                    int_arg("--target-dwell-minutes"),
                ),
            ),
            "lane-list": (
                "list cross-dock lanes",
                lambda db, a: (crossdock.list_lanes(db, a.plant, a.status, a.limit), 0),
                ("--plant", "--status", LIMIT),
            ),
            "lane-status": (
                "move a cross-dock lane to a status",
                lambda db, a: (
                    crossdock.set_lane_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                ("code", "status"),
            ),
            "shipment-create": (
                "create an expected cross-dock shipment",
                _shipment_create,
                (
                    req("--code"),
                    req("--lane"),
                    req("--source-kind"),
                    req("--destination-kind"),
                    req("--expected-at"),
                    int_arg("--pallets"),
                    int_arg("--weight-grams"),
                    "--supplier",
                    "--customer",
                    "--transfer",
                    "--appointment",
                    "--destination-customer",
                    "--destination-plant",
                    "--route",
                ),
            ),
            "shipment-list": (
                "list cross-dock shipments",
                lambda db, a: (
                    crossdock.list_shipments(db, a.lane, a.status, a.limit),
                    0,
                ),
                ("--lane", "--status", LIMIT),
            ),
            "shipment-show": (
                "show one cross-dock shipment",
                lambda db, a: (crossdock.get_shipment(db, a.code), 0),
                ("code",),
            ),
            "shipment-line": (
                "declare an expected item line on a shipment",
                lambda db, a: (
                    crossdock_sortation.add_line(db, c.actor_from(a), a.code, a.item, a.quantity),
                    0,
                ),
                ("code", req("--item"), int_arg("--quantity")),
            ),
            "shipment-sort": (
                "sort pieces into a bin, declaring damaged pieces",
                lambda db, a: (
                    crossdock_sortation.record_sort(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.item,
                        a.bin,
                        a.quantity,
                        a.damaged,
                        a.at,
                    ),
                    0,
                ),
                (
                    "code",
                    req("--item"),
                    req("--bin"),
                    int_arg("--quantity"),
                    int_arg("--damaged"),
                    req("--at"),
                ),
            ),
            "shipment-load": (
                "load sorted pieces outbound",
                lambda db, a: (
                    crossdock_sortation.load_line(
                        db, c.actor_from(a), a.code, a.item, a.quantity, a.at
                    ),
                    0,
                ),
                ("code", req("--item"), int_arg("--quantity"), req("--at")),
            ),
            "shipment-advance": (
                "receive/stage/depart/hold/release/cancel a shipment",
                lambda db, a: (
                    crossdock_flow.advance_shipment(
                        db, c.actor_from(a), a.code, a.action, a.at, a.reason or ""
                    ),
                    0,
                ),
                ("code", "action", req("--at"), "--reason"),
            ),
            "crossdock-dwell": (
                "open shipment ages and dwell breaches (exit 1 on breach)",
                _dwell,
                (req("--as-of"), "--lane"),
            ),
        },
    )
