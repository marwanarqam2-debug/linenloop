"""Fleet command groups: vehicle-service and fuel.

Split out of :mod:`linenloop.cli.logistics` (round CA), which keeps
territory and zone; logistics.register calls these registrars in the
same position as before, so group and leaf order are unchanged.
Negative reports exit 1: due vehicle work and fuel anomalies.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import fuel, vehicle_maintenance
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
# Defined from common rather than imported from logistics: logistics
# imports this module to register it, so the dependency must not cycle.
AS_OF = req("--as-of")

__all__ = ["register_fuel", "register_vehicle_service"]


def _service_schedule(db: Database, a: Args) -> Result:
    return (
        vehicle_maintenance.set_schedule(
            db,
            c.actor_from(a),
            a.vehicle,
            a.kind,
            a.interval_days if a.interval_days >= 0 else None,
            a.interval_km if a.interval_km >= 0 else None,
            a.last_done_on,
            a.last_odometer_km if a.last_odometer_km >= 0 else None,
        ),
        0,
    )


_service_schedules = c.call_handler(vehicle_maintenance.list_schedules, "vehicle")


_service_record = c.call_handler(
    vehicle_maintenance.record_event,
    "code",
    "vehicle",
    "kind",
    "performed_on",
    "odometer_km",
    "cost_cents",
    "downtime_hours",
    "provider",
    "notes",
    actor=True,
)


_service_events = c.call_handler(vehicle_maintenance.list_events, "vehicle", "kind", "limit")


def _service_due(db: Database, a: Args) -> Result:
    rows = vehicle_maintenance.due_report(db, a.as_of, a.within_days, a.within_km)
    return rows, 1 if rows else 0


def register_vehicle_service(groups: SubParsers) -> None:
    g = c.add_group(groups, "vehicle-service", "vehicle service schedules and events")
    c.register_table(
        g,
        {
            "schedule": (
                "set a service schedule",
                _service_schedule,
                c.spec(
                    "vehicle! kind! interval-days:int=-1 interval-km:int=-1",
                    "last-done-on last-odometer-km:int=-1",
                ),
            ),
            "schedules": ("list service schedules", _service_schedules, c.spec("vehicle")),
            "record": (
                "record a maintenance event",
                _service_record,
                c.spec(
                    "code! vehicle! kind! performed-on! odometer-km:int!",
                    "cost-cents:int=0 downtime-hours:int=0 provider:default=",
                    "notes:default=",
                ),
            ),
            "due": (
                "due schedules (exit 1 when any)",
                _service_due,
                (AS_OF, int_arg("--within-days", 30), int_arg("--within-km", 1000)),
            ),
        },
    )
    c.list_leaf(g, "list maintenance events", _service_events, "--vehicle", "--kind")
    c.show_leaf(g, "maintenance event", vehicle_maintenance.get_event)
    c.period_leaf(
        g, "downtime", "downtime and spend by vehicle", vehicle_maintenance.downtime_report
    )
    c.period_leaf(
        g, "cost-per-km", "maintenance cost per km", vehicle_maintenance.cost_per_km_report
    )


_fuel_record = c.call_handler(
    fuel.record_purchase,
    "code",
    "vehicle",
    "purchased_on",
    "litres_milli",
    "cost_cents",
    "odometer_km",
    "station",
    "full_tank",
    actor=True,
)


_fuel_list = c.call_handler(fuel.list_purchases, "vehicle", "limit")


_fuel_segments = c.call_handler(fuel.consumption_segments, "vehicle")


_fuel_summary = c.call_handler(fuel.consumption_summary, "vehicle")


def _fuel_anomalies(db: Database, a: Args) -> Result:
    rows = fuel.anomalies(db, a.vehicle, a.threshold_bps, a.min_prior_segments)
    return rows, 1 if rows else 0


_fuel_monthly = c.call_handler(fuel.monthly_summary, "period_start", "period_end", "vehicle")


def register_fuel(groups: SubParsers) -> None:
    g = c.add_group(groups, "fuel", "fuel purchases and consumption")
    c.register_table(
        g,
        {
            "record": (
                "record a fuel purchase",
                _fuel_record,
                (
                    req("--code"),
                    req("--vehicle"),
                    req("--purchased-on"),
                    int_arg("--litres-milli"),
                    int_arg("--cost-cents"),
                    int_arg("--odometer-km"),
                    dft("--station", ""),
                    flag("--full-tank", "the tank was filled to the brim"),
                ),
            ),
            "segments": ("full-tank consumption segments", _fuel_segments, c.spec("vehicle!")),
            "summary": ("weighted consumption summary", _fuel_summary, c.spec("vehicle!")),
            "anomalies": (
                "anomalies (exit 1 when any)",
                _fuel_anomalies,
                c.spec("vehicle threshold-bps:int=2000 min-prior-segments:int=3"),
            ),
            "monthly": ("monthly fuel summary", _fuel_monthly, c.spec("@period vehicle")),
        },
    )
    c.list_leaf(g, "list fuel purchases", _fuel_list, "--vehicle")
    c.show_leaf(g, "fuel purchase", fuel.get_purchase)
