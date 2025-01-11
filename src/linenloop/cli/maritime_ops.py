"""Maritime operations leaves: airline, rail, billing and reports.

Shares the ``maritime`` group registered in
:mod:`linenloop.cli.maritime`. List leaves are grouped by ``--kind``
and status leaves by entity kind, keeping the group to a catalogue
an operator can hold in mind. Exit 1 is the negative answer: a
billing detail that does not reconcile, a report carrying
shortfalls, losses or over-capacity commitments.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    maritime_airline,
    maritime_billing,
    maritime_capacity,
    maritime_cycles,
    maritime_flights,
    maritime_rail,
)
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, call = c.required, c.integer, c.call_handler
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
ai, ra, bi = maritime_airline, maritime_rail, maritime_billing
fl, cy, re_ = maritime_flights, maritime_cycles, maritime_capacity


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "station-add": (
                "add an airline station with daily piece capacity",
                call(
                    ai.add_station,
                    "code",
                    "name",
                    "airport_code",
                    "country",
                    "daily_capacity_pieces",
                    actor=True,
                ),
                c.spec("code! name! airport-code! country! daily-capacity-pieces:int!"),
            ),
            "blanket-programme-add": (
                "define an airline blanket programme at a station",
                call(
                    ai.add_blanket_programme,
                    "code",
                    "airline",
                    "station",
                    "blanket_kind",
                    "par_count",
                    "uplift_per_flight",
                    "unit_price",
                    "loss_charge",
                    actor=True,
                    money=("unit_price", "loss_charge"),
                ),
                c.spec(
                    "code! airline! station! blanket-kind! par-count:int!",
                    "uplift-per-flight:int! unit-price! loss-charge!",
                ),
            ),
            "flight-add": (
                "plan a flight blanket uplift (reserves station capacity)",
                call(
                    fl.add_flight_service,
                    "code",
                    "programme",
                    "flight_number",
                    "service_date",
                    "departs_at",
                    "uplift_count",
                    actor=True,
                ),
                (
                    req("--code"),
                    req("--programme"),
                    req("--flight-number"),
                    req("--service-date"),
                    req("--departs-at"),
                    ("--uplift-count", {"type": int}),
                ),
            ),
            "flight-advance": (
                "advance a flight (uplifted/returned/closed/cancelled)",
                call(
                    fl.advance_flight,
                    "code",
                    "status",
                    "return_count",
                    "on",
                    actor=True,
                ),
                (
                    "code",
                    req("--status"),
                    ("--return-count", {"type": int}),
                    "--on",
                ),
            ),
            "airline-list": (
                "stations, programmes or flights (--kind, --code detail)",
                call(fl.list_airline, "kind", "code", "status", "limit"),
                c.spec("kind code status @limit"),
            ),
            "airline-status": (
                "close/reopen a station or retire a blanket programme",
                call(ai.set_airline_status, "kind", "code", "status", actor=True),
                c.spec("kind! =code status!"),
            ),
            "depot-add": (
                "add a rail depot with daily set capacity",
                call(
                    ra.add_depot,
                    "code",
                    "name",
                    "city",
                    "capacity_sets_per_day",
                    actor=True,
                ),
                c.spec("code! name! city! capacity-sets-per-day:int!"),
            ),
            "sleeper-add": (
                "define a sleeper service exchanging sets at a depot",
                call(
                    ra.add_sleeper_service,
                    "code",
                    "operator",
                    "depot",
                    "route_name",
                    "sets_per_berth",
                    "cycle_days",
                    "unit_price",
                    "replacement",
                    actor=True,
                    money=("unit_price", "replacement"),
                ),
                c.spec(
                    "code! operator! depot! route-name! sets-per-berth:int!",
                    "cycle-days:int! unit-price! replacement!",
                ),
            ),
            "carriage-add": (
                "add a carriage with its berths to a sleeper service",
                call(
                    ra.add_carriage,
                    "code",
                    "service",
                    "carriage_number",
                    "berths",
                    actor=True,
                ),
                c.spec("code! service! carriage-number! berths:int!"),
            ),
            "depot-cycle-plan": (
                "plan a depot set exchange (reserves depot capacity)",
                call(
                    cy.plan_depot_cycle,
                    "code",
                    "service",
                    "cycle_date",
                    "depot",
                    actor=True,
                ),
                c.spec("code! service! cycle-date! depot"),
            ),
            "depot-cycle-advance": (
                "advance a depot cycle (delivered/collected/closed/cancelled)",
                call(
                    cy.advance_depot_cycle,
                    "code",
                    "status",
                    "sets_delivered",
                    "sets_collected",
                    "on",
                    actor=True,
                ),
                (
                    "code",
                    req("--status"),
                    ("--sets-delivered", {"type": int}),
                    ("--sets-collected", {"type": int}),
                    "--on",
                ),
            ),
            "rail-list": (
                "depots, services, carriages or cycles (--kind, --code detail)",
                call(cy.list_rail, "kind", "code", "status", "limit"),
                c.spec("kind code status @limit"),
            ),
            "rail-status": (
                "close a depot, retire a service, or move a carriage",
                call(ra.set_rail_status, "kind", "code", "status", actor=True),
                c.spec("kind! =code status!"),
            ),
            "billing-run": (
                "split period charges among payers, or finalise a run",
                call(
                    bi.run_billing,
                    "code",
                    "period_start",
                    "period_end",
                    "splits",
                    "finalise_on",
                    actor=True,
                ),
                c.spec("code! period-start period-end splits finalise-on"),
            ),
            "billing-list": (
                "billing runs, or one run with split lines (--code)",
                call(
                    bi.list_billing,
                    "code",
                    "status",
                    "limit",
                    negative_key="negative",
                ),
                c.spec("code status @limit"),
            ),
            "report": (
                "period report: overview/shortfalls/capacity/losses (exit 1 negative)",
                call(
                    re_.report,
                    "kind",
                    "period_start",
                    "period_end",
                    negative_key="negative",
                ),
                c.spec("kind! @period"),
            ),
        },
    )
