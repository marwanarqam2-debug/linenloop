"""Supply-chain command group: dock scheduling leaves and registration.

Cross-dock, returns and trolley leaves live in the sibling
``supply_crossdock`` / ``supply_returns`` / ``supply_trolleys``
modules; all register into the single ``supply-chain`` group.
Money arguments are decimal amounts parsed exactly to integer
cents; timestamps are explicit UTC moments. Exit-1 negative:
``dock-report`` with competing requests.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    delivery_windows,
    dock_appointment_flow,
    dock_appointments,
    dock_doors,
    dock_reports,
)
from linenloop.cli import common as c
from linenloop.cli import supply_crossdock, supply_returns, supply_trolleys
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _door_add(db: Database, a: Args) -> Result:
    return dock_doors.add_door(
        db,
        c.actor_from(a),
        a.code,
        a.plant,
        a.name,
        a.kind,
        a.open_time,
        a.close_time,
        a.max_pallets,
        a.max_weight_grams,
        parse_cents(a.detention, "detention per quarter"),
    ), 0


def _window_add(db: Database, a: Args) -> Result:
    return delivery_windows.add_window(
        db,
        c.actor_from(a),
        a.code,
        a.supplier,
        a.plant,
        a.weekdays,
        a.starts_on,
        a.ends_on,
        a.window_start,
        a.window_end,
        a.slot_minutes,
        a.max_pallets,
    ), 0


def _appointment_book(db: Database, a: Args) -> Result:
    return dock_appointments.book_appointment(
        db,
        c.actor_from(a),
        a.code,
        a.door,
        a.direction,
        a.source_kind,
        a.start,
        a.end,
        a.pallets,
        a.pieces,
        a.weight_grams,
        supplier_code=a.supplier,
        customer_code=a.customer,
        carrier_code=a.carrier,
        vehicle_code=a.vehicle,
        purchase_order_code=a.purchase_order,
        transfer_code=a.transfer,
        route_code=a.route,
        vehicle_registration=a.vehicle_registration or "",
    ), 0


def _dock_report(db: Database, a: Args) -> Result:
    report = dock_reports.dock_report(db, a.plant, a.date)
    return report, 1 if report["conflicts"] else 0


def _register_dock(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "door-add": (
                "add a dock door",
                _door_add,
                (
                    req("--code"),
                    req("--plant"),
                    req("--name"),
                    req("--kind"),
                    req("--open-time"),
                    req("--close-time"),
                    int_arg("--max-pallets"),
                    int_arg("--max-weight-grams"),
                    req("--detention"),
                ),
            ),
            "door-list": (
                "list dock doors",
                lambda db, a: (
                    dock_doors.list_doors(db, a.plant, a.status, a.limit),
                    0,
                ),
                ("--plant", "--status", LIMIT),
            ),
            "door-show": (
                "show one dock door",
                lambda db, a: (dock_doors.get_door(db, a.code), 0),
                ("code",),
            ),
            "door-status": (
                "move a dock door to a status",
                lambda db, a: (
                    dock_doors.set_door_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                ("code", "status"),
            ),
            "window-add": (
                "add a supplier delivery window",
                _window_add,
                (
                    req("--code"),
                    req("--supplier"),
                    req("--plant"),
                    req("--weekdays"),
                    req("--starts-on"),
                    req("--ends-on"),
                    req("--window-start"),
                    req("--window-end"),
                    int_arg("--slot-minutes"),
                    int_arg("--max-pallets"),
                ),
            ),
            "window-list": (
                "list supplier delivery windows",
                lambda db, a: (
                    delivery_windows.list_windows(db, a.supplier, a.plant, a.status, a.limit),
                    0,
                ),
                ("--supplier", "--plant", "--status", LIMIT),
            ),
            "window-show": (
                "show one delivery window",
                lambda db, a: (delivery_windows.get_window(db, a.code), 0),
                ("code",),
            ),
            "window-status": (
                "move a delivery window to a status",
                lambda db, a: (
                    delivery_windows.set_window_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                ("code", "status"),
            ),
            "appointment-book": (
                "book a dock appointment",
                _appointment_book,
                (
                    req("--code"),
                    req("--door"),
                    req("--direction"),
                    req("--source-kind"),
                    req("--start"),
                    req("--end"),
                    int_arg("--pallets"),
                    int_arg("--pieces"),
                    int_arg("--weight-grams"),
                    "--supplier",
                    "--customer",
                    "--carrier",
                    "--vehicle",
                    "--purchase-order",
                    "--transfer",
                    "--route",
                    "--vehicle-registration",
                ),
            ),
            "appointment-list": (
                "list dock appointments",
                lambda db, a: (
                    dock_appointments.list_appointments(
                        db, a.door, a.plant, a.status, a.date, a.limit
                    ),
                    0,
                ),
                ("--door", "--plant", "--status", "--date", LIMIT),
            ),
            "appointment-show": (
                "show one dock appointment",
                lambda db, a: (dock_appointments.get_appointment(db, a.code), 0),
                ("code",),
            ),
            "appointment-advance": (
                "confirm/check-in/start/complete/no-show/cancel an appointment",
                lambda db, a: (
                    dock_appointment_flow.advance_appointment(
                        db, c.actor_from(a), a.code, a.action, a.at, a.reason or ""
                    ),
                    0,
                ),
                ("code", "action", req("--at"), "--reason"),
            ),
            "appointment-reschedule": (
                "move a requested or confirmed appointment",
                lambda db, a: (
                    dock_appointment_flow.reschedule_appointment(
                        db, c.actor_from(a), a.code, a.start, a.end
                    ),
                    0,
                ),
                ("code", req("--start"), req("--end")),
            ),
            "dock-report": (
                "door utilisation and competing requests (exit 1 on conflicts)",
                _dock_report,
                (req("--plant"), req("--date")),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "supply-chain",
        "dock scheduling, cross-dock, returns centre, trolley fleet",
    )
    _register_dock(group)
    supply_crossdock.register_crossdock(group)
    supply_returns.register_returns(group)
    supply_trolleys.register_trolleys(group)
