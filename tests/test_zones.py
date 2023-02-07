"""Geo helpers and delivery zones: bands, classification, revenue."""

from __future__ import annotations

import pytest

from linenloop import geo, zones
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import plan_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.sites import add_site

ACTOR = "sam"


def test_haversine_and_bearing() -> None:
    assert geo.haversine_km_milli(51.5, -0.12, 51.5, -0.12) == 0
    assert geo.haversine_km_milli(51.5, -0.12, 52.5, -0.12) == 111195
    assert geo.haversine_km_milli(51.5, -0.12, 51.51, -0.12) == 1112
    assert geo.haversine_km_milli(51.5, -0.12, 51.5, -0.02) == 6922
    assert geo.bearing_milli_degrees(51.5, -0.12, 51.6, -0.12) == 0
    assert geo.bearing_milli_degrees(51.5, -0.12, 51.5, -0.02) == 89961
    assert geo.bearing_milli_degrees(51.5, -0.12, 51.4, -0.12) == 180000
    assert geo.bearing_milli_degrees(51.5, -0.12, 51.5, -0.12) == 0
    with pytest.raises(ValidationError):
        geo.haversine_km_milli(91.0, 0.0, 51.5, -0.12)
    with pytest.raises(ValidationError):
        geo.require_point(51.5, 181.0)


def test_centroid_bounding_box_and_radius() -> None:
    centre = geo.centroid([(51.5, -0.12), (51.6, -0.02)])
    assert centre["latitude"] == 51.55
    assert centre["points"] == 2
    with pytest.raises(ValidationError):
        geo.centroid([])
    box = geo.bounding_box([(51.5, -0.12), (51.6, -0.02)])
    assert box == {
        "min_latitude": 51.5,
        "max_latitude": 51.6,
        "min_longitude": -0.12,
        "max_longitude": -0.02,
        "points": 2,
        "padding_km_milli": 0,
    }
    padded = geo.bounding_box([(51.5, -0.12)], padding_km_milli=11132)
    assert padded["min_latitude"] == pytest.approx(51.4)
    assert padded["max_latitude"] == pytest.approx(51.6)
    assert geo.within_radius(51.5, -0.12, 51.51, -0.12, 1112) is True
    assert geo.within_radius(51.5, -0.12, 51.51, -0.12, 1111) is False


def test_route_distance_and_nearest_neighbour() -> None:
    points = [(51.5, -0.12), (51.51, -0.12), (51.52, -0.12)]
    assert geo.route_distance_km_milli(points) == 2224
    assert geo.route_distance_km_milli(points, return_to_start=True) == 4448
    assert geo.route_distance_km_milli([(51.5, -0.12)]) == 0
    ordered = geo.nearest_neighbour_order(
        (51.5, -0.12), [("C", 51.53, -0.12), ("A", 51.51, -0.12), ("B", 51.52, -0.12)]
    )
    assert [entry["code"] for entry in ordered] == ["A", "B", "C"]
    assert [entry["leg_km_milli"] for entry in ordered] == [1112, 1112, 1112]
    assert ordered[-1]["cumulative_km_milli"] == 3336
    with pytest.raises(ValidationError):
        geo.nearest_neighbour_order((51.5, -0.12), [("A", 51.51, -0.12), ("A", 51.52, -0.12)])


@pytest.fixture()
def seeded(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", latitude=51.5, longitude=-0.12)
    add_plant(db, ACTOR, "SOUTH", "South plant", latitude=51.3, longitude=-0.12)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    # 0.01 degree north of NORTH: 1112 milli-km. 0.1 degree: 11119.
    add_site(db, ACTOR, "HTL-01", "near", "Near", latitude=51.51, longitude=-0.12)
    add_site(db, ACTOR, "HTL-01", "far", "Far", latitude=51.6, longitude=-0.12)
    add_site(db, ACTOR, "HTL-01", "lost", "No coordinates")
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    zones.add_zone(db, ACTOR, "Z-INNER", "Inner", "NORTH", 0, 5000, 450, min_order_cents=2000)
    zones.add_zone(db, ACTOR, "Z-OUTER", "Outer", "NORTH", 5000, 20000, 900)


def test_zone_overlap_refused_per_plant(db: Database, seeded: None) -> None:
    with pytest.raises(ConflictError):
        zones.add_zone(db, ACTOR, "Z-MID", "Mid", "NORTH", 4000, 6000, 100)
    # The same band on another plant is fine, and adjacency is fine.
    zones.add_zone(db, ACTOR, "Z-SOUTH", "South inner", "SOUTH", 0, 5000, 300)
    zones.add_zone(db, ACTOR, "Z-FAR", "Far", "NORTH", 20000, 40000, 1500)
    with pytest.raises(ValidationError):
        zones.add_zone(db, ACTOR, "Z-BAD", "Bad", "NORTH", 40000, 40000, 100)
    with pytest.raises(ConflictError):
        zones.add_zone(db, ACTOR, "Z-INNER", "Again", "NORTH", 40000, 50000, 100)
    assert [z["code"] for z in zones.list_zones(db, plant_code="NORTH")] == [
        "Z-INNER",
        "Z-OUTER",
        "Z-FAR",
    ]


def test_zone_status_and_reactivation_overlap(db: Database, seeded: None) -> None:
    zones.set_zone_status(db, ACTOR, "Z-OUTER", "paused")
    # While paused, a replacement band may take the space...
    zones.add_zone(db, ACTOR, "Z-NEW", "New outer", "NORTH", 5000, 20000, 800)
    # ...so reactivating the old band now overlaps and is refused.
    with pytest.raises(ConflictError):
        zones.set_zone_status(db, ACTOR, "Z-OUTER", "active")
    with pytest.raises(StateError):
        zones.set_zone_status(db, ACTOR, "Z-OUTER", "paused")
    assert zones.get_zone(db, "Z-OUTER")["status"] == "paused"


def test_classify_site_by_contract_plant(db: Database, seeded: None) -> None:
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", site_code="near", plant_code="NORTH")
    set_contract_line(db, ACTOR, "C-1", "SHT-Q", 100)
    set_contract_status(db, ACTOR, "C-1", "active")
    near = zones.classify_site(db, "HTL-01", "near")
    assert near == {
        "customer_code": "HTL-01",
        "site_code": "near",
        "classified": True,
        "reason": "",
        "plant_code": "NORTH",
        "distance_km_milli": 1112,
        "zone_code": "Z-INNER",
        "delivery_fee_cents": 450,
        "min_order_cents": 2000,
    }
    far = zones.classify_site(db, "HTL-01", "far", "NORTH")
    assert far["distance_km_milli"] == 11119
    assert far["zone_code"] == "Z-OUTER"
    assert far["delivery_fee_cents"] == 900


def test_classify_unclassifiable_reasons(db: Database, seeded: None) -> None:
    lost = zones.classify_site(db, "HTL-01", "lost")
    assert lost["classified"] is False
    assert lost["reason"] == "site_no_coordinates"
    add_plant(db, ACTOR, "EAST", "East plant")  # no coordinates
    east = zones.classify_site(db, "HTL-01", "near", "EAST")
    assert east["reason"] == "plant_no_coordinates"
    assert east["plant_code"] == "EAST"
    add_site(db, ACTOR, "HTL-01", "remote", "Remote", latitude=52.5, longitude=-0.12)
    remote = zones.classify_site(db, "HTL-01", "remote", "NORTH")
    assert remote["reason"] == "outside_bands"
    assert remote["distance_km_milli"] == 111195
    with pytest.raises(NotFoundError):
        zones.classify_site(db, "HTL-01", "nope")


def test_quote_delivery_minimum_order(db: Database, seeded: None) -> None:
    quote = zones.quote_delivery(db, "NORTH", 1112, order_cents=1500)
    assert quote["zone_code"] == "Z-INNER"
    assert quote["delivery_fee_cents"] == 450
    assert quote["meets_minimum"] is False
    assert quote["shortfall_cents"] == 500
    assert zones.quote_delivery(db, "NORTH", 1112, order_cents=2000)["meets_minimum"] is True
    # Half-open bands: exactly 5000 milli-km is the outer band.
    assert zones.zone_for_distance(db, "NORTH", 5000)["code"] == "Z-OUTER"  # type: ignore[index]
    outside = zones.quote_delivery(db, "NORTH", 99999)
    assert outside["zone_code"] is None
    assert outside["delivery_fee_cents"] is None


def test_classify_all_and_no_coordinates(db: Database, seeded: None) -> None:
    result = zones.classify_all_sites(db, "NORTH")
    assert result["classified"] == 2
    assert result["unclassified"] == 1
    assert result["unclassified_reasons"] == {"site_no_coordinates": 1}
    rows = zones.sites_without_coordinates(db)
    assert [(r["customer_code"], r["site_code"]) for r in rows] == [("HTL-01", "lost")]


def test_zone_revenue_report(db: Database, seeded: None) -> None:
    for code, site, day in [
        ("D-1", "near", "2027-02-01"),
        ("D-2", "near", "2027-02-03"),
        ("D-3", "far", "2027-02-01"),
        ("D-4", "lost", "2027-02-01"),
    ]:
        contract = f"C-{code}"
        add_contract(
            db, ACTOR, contract, "HTL-01", "2027-01-01", site_code=site, plant_code="NORTH"
        )
        set_contract_line(db, ACTOR, contract, "SHT-Q", 100)
        set_contract_status(db, ACTOR, contract, "active")
        plan_delivery(db, ACTOR, code, contract, day)
    report = zones.zone_revenue_report(db, "2027-02-01", "2027-02-28")
    assert report["deliveries"] == 4
    assert report["classified_deliveries"] == 3
    assert report["unclassified_deliveries"] == 1
    assert report["unclassified_reasons"] == {"site_no_coordinates": 1}
    assert report["revenue_cents"] == 450 * 2 + 900
    rows = {row["zone_code"]: row for row in report["zones"]}
    assert rows["Z-INNER"]["deliveries"] == 2
    assert rows["Z-INNER"]["revenue_cents"] == 900
    assert rows["Z-OUTER"]["fee_cents_each"] == 900
