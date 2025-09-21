"""Electric-fleet command group: registry, chargers, tariffs, sessions.

Energy flags are watt-hours, power watts and rates cents per kWh,
named so (``--battery-wh``, ``--cents-per-kwh``), because a
charging cost must be reproducible to the cent from the command
line. Exit 1 is the negative answer: an incompatible
vehicle/charger pair, a quote that cannot charge, a report with
no sessions. Moments decisions depend on are explicit flags;
nothing reads the clock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import efleet_charging, efleet_registry, efleet_tariffs
from linenloop.cli import common as c
from linenloop.cli.efleet_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
rg, ch, tf = efleet_registry, efleet_charging, efleet_tariffs


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "efleet",
        "electric fleet: ev registry, charging, battery health, route carbon",
    )
    c.register_table(
        group,
        {
            "ev-add": (
                "draft an ev record for an existing vehicle",
                call(
                    rg.add_ev,
                    "code",
                    "vehicle",
                    "name",
                    "connector",
                    "battery_wh",
                    "usable_wh",
                    "rated_range_m",
                    "consumption_wh_per_km",
                    "max_charge_w",
                    actor=True,
                    kw={"in_service_on": "in_service_on"},
                ),
                c.spec(
                    "code! vehicle! name! connector! battery-wh:int!",
                    "usable-wh:int! rated-range-m:int!",
                    "consumption-wh-per-km:int! max-charge-w:int! in-service-on:default=",
                ),
            ),
            "ev-list": (
                "ev records",
                call(rg.list_evs, "status", "vehicle", "limit"),
                c.spec("status vehicle @limit"),
            ),
            "ev-show": (
                "one ev record",
                call(rg.get_ev, "code"),
                c.spec("=code"),
            ),
            "ev-status": (
                "move an ev record to a status",
                call(rg.set_ev_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "charger-add": (
                "draft a depot charging point",
                call(
                    rg.add_charger,
                    "code",
                    "plant",
                    "name",
                    "connector",
                    "max_power_w",
                    actor=True,
                    kw={"bays": "bays", "peak_cap_w": "peak_cap_w"},
                ),
                c.spec(
                    "code! plant! name! connector! max-power-w:int!",
                    "bays:int=1 peak-cap-w:int=0",
                ),
            ),
            "charger-list": (
                "depot chargers",
                call(rg.list_chargers, "status", "plant", "limit"),
                c.spec("status plant @limit"),
            ),
            "charger-status": (
                "move a charger to a status",
                call(rg.set_charger_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "compatibility": (
                "can this ev charge here (exit 1 when not)",
                call(
                    rg.compatibility,
                    "ev",
                    "charger",
                    negative_unless_key="compatible",
                ),
                c.spec("ev! charger!"),
            ),
            "tariff-add": (
                "draft a time-of-use charging tariff",
                call(
                    tf.add_tariff,
                    "code",
                    "name",
                    "window_start",
                    "window_end",
                    "cents_per_kwh",
                    "carbon_g_per_kwh",
                    "effective_from",
                    actor=True,
                    kw={"effective_to": "effective_to"},
                ),
                c.spec(
                    "code! name! window-start! window-end!",
                    "cents-per-kwh:int! carbon-g-per-kwh:int!",
                    "effective-from! effective-to:default=",
                ),
            ),
            "tariff-list": (
                "charging tariffs",
                call(tf.list_tariffs, "status", "limit"),
                c.spec("status @limit"),
            ),
            "tariff-status": (
                "move a tariff to a status",
                call(tf.set_tariff_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "session-record": (
                "record a metered charging session",
                call(
                    ch.record_session,
                    "code",
                    "ev",
                    "charger",
                    "started_at",
                    "ended_at",
                    "meter_start_wh",
                    "meter_end_wh",
                    "start_soc_bps",
                    "end_soc_bps",
                    actor=True,
                    kw={"tariff_code": "tariff"},
                ),
                c.spec(
                    "code! ev! charger! started-at! ended-at!",
                    "meter-start-wh:int! meter-end-wh:int!",
                    "start-soc-bps:int! end-soc-bps:int! tariff:default=",
                ),
            ),
            "session-list": (
                "charging sessions",
                call(ch.list_sessions, "ev", "charger", "status", "limit"),
                c.spec("ev charger status @limit"),
            ),
            "session-show": (
                "one charging session",
                call(ch.get_session, "code"),
                c.spec("=code"),
            ),
            "session-void": (
                "void a charging session",
                call(ch.void_session, "code", actor=True),
                c.spec("=code"),
            ),
            "charge-quote": (
                "price a hypothetical charge (exit 1 when incompatible)",
                call(
                    ch.quote_charge,
                    "ev",
                    "charger",
                    "energy_wh",
                    "at",
                    negative_unless_key="compatible",
                ),
                c.spec("ev! charger! energy-wh:int! at!"),
            ),
            "charging-report": (
                "session energy, cost and carbon for a period",
                call(ch.charging_report, "period_start", "period_end"),
                c.spec("@period"),
            ),
        },
    )
    register_ops(group)
