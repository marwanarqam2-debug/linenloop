"""Territory rebalancing suggestions and application."""

from __future__ import annotations

from conftest import make_site_delivery
from linenloop import territories, territory_rebalance
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.sites import add_site

ACTOR = "sam"


def _seed(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", latitude=51.5, longitude=-0.12)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    for site, lat in (("busy-a", 51.51), ("busy-b", 51.52), ("quiet", 51.53)):
        add_site(db, ACTOR, "HTL-01", site, site.title(), latitude=lat, longitude=-0.12)
    territories.add_territory(db, ACTOR, "T-BUSY", "Busy round", "NORTH")
    territories.add_territory(db, ACTOR, "T-QUIET", "Quiet round", "NORTH")
    territories.assign_site(db, ACTOR, "T-BUSY", "HTL-01", "busy-a")
    territories.assign_site(db, ACTOR, "T-BUSY", "HTL-01", "busy-b")
    territories.assign_site(db, ACTOR, "T-QUIET", "HTL-01", "quiet")
    # Busy round: six deliveries split 4/2 across its sites; quiet: one.
    for index in range(4):
        make_site_delivery(db, f"D-A{index}", "HTL-01", "busy-a", "2027-02-10")
    for index in range(2):
        make_site_delivery(db, f"D-B{index}", "HTL-01", "busy-b", "2027-02-12")
    make_site_delivery(db, "D-Q0", "HTL-01", "quiet", "2027-02-08")


def test_suggest_rebalance_moves_best_site(db: Database) -> None:
    _seed(db)
    plan = territory_rebalance.suggest_rebalance(db, "2027-02-28")
    assert plan["spread_before"] == 5
    assert len(plan["moves"]) == 1
    move = plan["moves"][0]
    # Moving busy-b (2) leaves 4 vs 3; moving busy-a (4) would flip to 2 vs 5.
    assert move["site_code"] == "busy-b"
    assert move["from_territory"] == "T-BUSY"
    assert move["to_territory"] == "T-QUIET"
    assert plan["spread_after"] == 1
    assert plan["loads_after"] == {"T-BUSY": 4, "T-QUIET": 3}
    # A suggestion alone changes nothing.
    assert territories.site_territory(db, "HTL-01", "busy-b")["territory_code"] == "T-BUSY"


def test_apply_rebalance_moves_site(db: Database) -> None:
    _seed(db)
    applied = territory_rebalance.apply_rebalance(db, ACTOR, "2027-02-28")
    assert applied["applied"] == 1
    assert territories.site_territory(db, "HTL-01", "busy-b")["territory_code"] == "T-QUIET"
    balance = territories.workload_balance(db, "2027-02-28")
    loads = {row["territory_code"]: row["deliveries"] for row in balance["territories"]}
    assert loads == {"T-BUSY": 4, "T-QUIET": 3}


def test_balanced_territories_suggest_nothing(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant")
    territories.add_territory(db, ACTOR, "T-1", "Only round", "NORTH")
    plan = territory_rebalance.suggest_rebalance(db, "2027-02-28")
    assert plan["moves"] == []
    assert plan["spread_before"] == 0
