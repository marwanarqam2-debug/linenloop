"""Logistics command groups: territory, zone, vehicle-service, fuel.

Negative reports exit 1: unassigned sites, imbalance, unclassified
work, due vehicle work and fuel anomalies."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    fuel,
    territories,
    territory_rebalance,
    vehicle_maintenance,
    zones,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
AS_OF = req("--as-of")


_territory_add = c.call_handler(territories.add_territory, "code", "name", "plant", actor=True)


_territory_list = c.call_handler(territories.list_territories, "status", "plant", "limit")


_territory_assign = c.call_handler(territories.assign_site, "code", "customer", "site", actor=True)


_territory_unassign = c.call_handler(
    territories.unassign_site, "code", "customer", "site", actor=True
)


_territory_sites = c.call_handler(territories.list_territory_sites, "code")


def _territory_unassigned(db: Database, a: Args) -> Result:
    rows = territories.unassigned_sites(db, a.limit)
    return rows, 1 if rows else 0


_territory_coverage = c.call_handler(
    territories.coverage_report, "as_of", negative_key="unassigned_site_count"
)


def _territory_balance(db: Database, a: Args) -> Result:
    result = territories.workload_balance(db, a.as_of)
    return result, 1 if result["imbalance_bps"] > 2000 else 0


_territory_rebalance = c.call_handler(
    territory_rebalance.suggest_rebalance, "as_of", "max_moves", negative_key="moves"
)


def _territory_rebalance_apply(db: Database, a: Args) -> Result:
    result = territory_rebalance.apply_rebalance(db, c.actor_from(a), a.as_of, a.max_moves)
    return result, 0


def _register_territory(groups: SubParsers) -> None:
    g = c.add_group(groups, "territory", "territories and site assignment")
    c.register_table(
        g,
        {
            "add": ("add a territory", _territory_add, (req("--code"), req("--name"), "--plant")),
            "assign": (
                "assign a site",
                _territory_assign,
                ("code", req("--customer"), req("--site")),
            ),
            "unassign": (
                "unassign a site",
                _territory_unassign,
                ("code", req("--customer"), req("--site")),
            ),
            "sites": ("list a territory's sites", _territory_sites, ("code",)),
            "unassigned": (
                "unassigned sites (exit 1 when any)",
                _territory_unassigned,
                (LIMIT,),
            ),
            "coverage": (
                "28-day coverage (exit 1 if unassigned)",
                _territory_coverage,
                (AS_OF,),
            ),
            "balance": (
                "balance (exit 1 over 2000 bps)",
                _territory_balance,
                (AS_OF,),
            ),
            "rebalance": (
                "suggested site moves (exit 1 when moves exist)",
                _territory_rebalance,
                (AS_OF, int_arg("--max-moves", 10)),
            ),
            "rebalance-apply": (
                "apply suggested site moves",
                _territory_rebalance_apply,
                (AS_OF, int_arg("--max-moves", 10)),
            ),
        },
    )
    c.list_leaf(g, "list territories", _territory_list, "--status", "--plant")
    c.show_leaf(g, "territory", territories.get_territory)
    c.register_status_verbs(
        g,
        "territory",
        (("pause", "paused"), ("activate", "active"), ("retire", "retired")),
        territories.set_territory_status,
    )


_zone_add = c.call_handler(
    zones.add_zone,
    "code",
    "name",
    "plant",
    "min_km_milli",
    "max_km_milli",
    "fee_cents",
    "min_order_cents",
    actor=True,
)


_zone_list = c.call_handler(zones.list_zones, "plant", "status", "limit")


_zone_classify = c.call_handler(
    zones.classify_site, "customer", "site", "plant", negative_unless_key="classified"
)


_zone_classify_all = c.call_handler(zones.classify_all_sites, "plant", negative_key="unclassified")


_zone_quote = c.call_handler(
    zones.quote_delivery,
    "plant",
    "distance_km_milli",
    "order_cents",
    negative_unless_key="zone_code",
)


def _zone_no_coordinates(db: Database, a: Args) -> Result:
    rows = zones.sites_without_coordinates(db, a.limit)
    return rows, 1 if rows else 0


_zone_revenue = c.call_handler(
    zones.zone_revenue_report, "period_start", "period_end", negative_key="unclassified_deliveries"
)


def _register_zone(groups: SubParsers) -> None:
    g = c.add_group(groups, "zone", "delivery zones by distance band")
    c.register_table(
        g,
        {
            "add": (
                "add a distance band for a plant",
                _zone_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--plant"),
                    int_arg("--min-km-milli"),
                    int_arg("--max-km-milli"),
                    int_arg("--fee-cents"),
                    int_arg("--min-order-cents", 0),
                ),
            ),
            "classify": (
                "classify a site (exit 1 if unclassifiable)",
                _zone_classify,
                (req("--customer"), req("--site"), "--plant"),
            ),
            "classify-all": (
                "classify all sites (exit 1 if any)",
                _zone_classify_all,
                ("--plant",),
            ),
            "quote": (
                "quote a drop (exit 1 outside bands)",
                _zone_quote,
                (req("--plant"), int_arg("--distance-km-milli"), int_arg("--order-cents", 0)),
            ),
            "no-coordinates": (
                "sites without coordinates (exit 1)",
                _zone_no_coordinates,
                (LIMIT,),
            ),
            "revenue": (
                "fee revenue by zone (exit 1 if any)",
                _zone_revenue,
                PERIOD,
            ),
        },
    )
    c.list_leaf(g, "list zones", _zone_list, "--plant", "--status")
    c.show_leaf(g, "zone", zones.get_zone)
    c.register_status_verbs(
        g,
        "zone",
        (("pause", "paused"), ("activate", "active"), ("retire", "retired")),
        zones.set_zone_status,
    )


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


def _register_vehicle_service(groups: SubParsers) -> None:
    g = c.add_group(groups, "vehicle-service", "vehicle service schedules and events")
    c.register_table(
        g,
        {
            "schedule": (
                "set a service schedule",
                _service_schedule,
                (
                    req("--vehicle"),
                    req("--kind"),
                    int_arg("--interval-days", -1),
                    int_arg("--interval-km", -1),
                    "--last-done-on",
                    int_arg("--last-odometer-km", -1),
                ),
            ),
            "schedules": ("list service schedules", _service_schedules, ("--vehicle",)),
            "record": (
                "record a maintenance event",
                _service_record,
                (
                    req("--code"),
                    req("--vehicle"),
                    req("--kind"),
                    req("--performed-on"),
                    int_arg("--odometer-km"),
                    int_arg("--cost-cents", 0),
                    int_arg("--downtime-hours", 0),
                    dft("--provider", ""),
                    dft("--notes", ""),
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


def _register_fuel(groups: SubParsers) -> None:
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
            "segments": ("full-tank consumption segments", _fuel_segments, (req("--vehicle"),)),
            "summary": ("weighted consumption summary", _fuel_summary, (req("--vehicle"),)),
            "anomalies": (
                "anomalies (exit 1 when any)",
                _fuel_anomalies,
                ("--vehicle", int_arg("--threshold-bps", 2000), int_arg("--min-prior-segments", 3)),
            ),
            "monthly": ("monthly fuel summary", _fuel_monthly, (*PERIOD, "--vehicle")),
        },
    )
    c.list_leaf(g, "list fuel purchases", _fuel_list, "--vehicle")
    c.show_leaf(g, "fuel purchase", fuel.get_purchase)


def register(groups: SubParsers) -> None:
    _register_territory(groups)
    _register_zone(groups)
    _register_vehicle_service(groups)
    _register_fuel(groups)
