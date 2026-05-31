"""Logistics command groups: territory, zone, vehicle-service, fuel.

Negative reports exit 1: unassigned sites, imbalance, unclassified
work, due vehicle work and fuel anomalies."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import territories, territory_rebalance, zones
from linenloop.cli import common as c
from linenloop.cli import logistics_fleet
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
AS_OF = req("--as-of")

__all__ = ["AS_OF", "register"]

# Old private names, so register() reads as it did before the split.
_register_vehicle_service = logistics_fleet.register_vehicle_service
_register_fuel = logistics_fleet.register_fuel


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
            "add": ("add a territory", _territory_add, c.spec("code! name! plant")),
            "assign": (
                "assign a site",
                _territory_assign,
                c.spec("=code customer! site!"),
            ),
            "unassign": (
                "unassign a site",
                _territory_unassign,
                c.spec("=code customer! site!"),
            ),
            "sites": ("list a territory's sites", _territory_sites, c.spec("=code")),
            "unassigned": (
                "unassigned sites (exit 1 when any)",
                _territory_unassigned,
                c.spec("@limit"),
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
                c.spec(
                    "code! name! plant! min-km-milli:int! max-km-milli:int!",
                    "fee-cents:int! min-order-cents:int=0",
                ),
            ),
            "classify": (
                "classify a site (exit 1 if unclassifiable)",
                _zone_classify,
                c.spec("customer! site! plant"),
            ),
            "classify-all": (
                "classify all sites (exit 1 if any)",
                _zone_classify_all,
                c.spec("plant"),
            ),
            "quote": (
                "quote a drop (exit 1 outside bands)",
                _zone_quote,
                c.spec("plant! distance-km-milli:int! order-cents:int=0"),
            ),
            "no-coordinates": (
                "sites without coordinates (exit 1)",
                _zone_no_coordinates,
                c.spec("@limit"),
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


def register(groups: SubParsers) -> None:
    _register_territory(groups)
    _register_zone(groups)
    _register_vehicle_service(groups)
    _register_fuel(groups)
