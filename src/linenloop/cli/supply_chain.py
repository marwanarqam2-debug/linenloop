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

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


_door_add = c.call_handler(
    dock_doors.add_door,
    "code",
    "plant",
    "name",
    "kind",
    "open_time",
    "close_time",
    "max_pallets",
    "max_weight_grams",
    "detention",
    actor=True,
    money=(("detention", "detention per quarter"),),
)


_window_add = c.call_handler(
    delivery_windows.add_window,
    "code",
    "supplier",
    "plant",
    "weekdays",
    "starts_on",
    "ends_on",
    "window_start",
    "window_end",
    "slot_minutes",
    "max_pallets",
    actor=True,
)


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


_dock_report = c.call_handler(dock_reports.dock_report, "plant", "date", negative_key="conflicts")


def _register_dock(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "door-add": (
                "add a dock door",
                _door_add,
                c.spec(
                    "code! plant! name! kind! open-time! close-time! max-pallets:int!",
                    "max-weight-grams:int! detention!",
                ),
            ),
            "door-list": (
                "list dock doors",
                lambda db, a: (
                    dock_doors.list_doors(db, a.plant, a.status, a.limit),
                    0,
                ),
                c.spec("plant status @limit"),
            ),
            "door-show": (
                "show one dock door",
                lambda db, a: (dock_doors.get_door(db, a.code), 0),
                c.spec("=code"),
            ),
            "door-status": (
                "move a dock door to a status",
                lambda db, a: (
                    dock_doors.set_door_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                c.spec("=code =status"),
            ),
            "window-add": (
                "add a supplier delivery window",
                _window_add,
                c.spec(
                    "code! supplier! plant! weekdays! starts-on! ends-on!",
                    "window-start! window-end! slot-minutes:int! max-pallets:int!",
                ),
            ),
            "window-list": (
                "list supplier delivery windows",
                lambda db, a: (
                    delivery_windows.list_windows(db, a.supplier, a.plant, a.status, a.limit),
                    0,
                ),
                c.spec("supplier plant status @limit"),
            ),
            "window-show": (
                "show one delivery window",
                lambda db, a: (delivery_windows.get_window(db, a.code), 0),
                c.spec("=code"),
            ),
            "window-status": (
                "move a delivery window to a status",
                lambda db, a: (
                    delivery_windows.set_window_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                c.spec("=code =status"),
            ),
            "appointment-book": (
                "book a dock appointment",
                _appointment_book,
                c.spec(
                    "code! door! direction! source-kind! start! end! pallets:int!",
                    "pieces:int! weight-grams:int! supplier customer carrier vehicle",
                    "purchase-order transfer route vehicle-registration",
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
                c.spec("door plant status date @limit"),
            ),
            "appointment-show": (
                "show one dock appointment",
                lambda db, a: (dock_appointments.get_appointment(db, a.code), 0),
                c.spec("=code"),
            ),
            "appointment-advance": (
                "confirm/check-in/start/complete/no-show/cancel an appointment",
                lambda db, a: (
                    dock_appointment_flow.advance_appointment(
                        db, c.actor_from(a), a.code, a.action, a.at, a.reason or ""
                    ),
                    0,
                ),
                c.spec("=code =action at! reason"),
            ),
            "appointment-reschedule": (
                "move a requested or confirmed appointment",
                lambda db, a: (
                    dock_appointment_flow.reschedule_appointment(
                        db, c.actor_from(a), a.code, a.start, a.end
                    ),
                    0,
                ),
                c.spec("=code start! end!"),
            ),
            "dock-report": (
                "door utilisation and competing requests (exit 1 on conflicts)",
                _dock_report,
                c.spec("plant! date!"),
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
