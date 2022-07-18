"""Time-window evaluation, 2-opt improvement, seeded invariants."""

from __future__ import annotations

import random

import pytest

from linenloop import route_optimisation as ro

DEPOT = (51.50, -0.12)
CONSTRAINTS = ro.Constraints(capacity_grams=500000, capacity_pieces=2000)


def stop(code: str, lat: float, lon: float, **kwargs: object) -> ro.Stop:
    return ro.Stop(code, lat, lon, **kwargs)  # type: ignore[arg-type]


def test_window_wait_and_late() -> None:
    stops = [
        stop("EARLY", 51.51, -0.12, window_start=600, window_end=660),
        stop("LATE", 51.60, -0.12, window_start=360, window_end=390),
    ]
    evaluation = ro.evaluate(stops, DEPOT, CONSTRAINTS)
    assert evaluation.legs[0].wait_minutes > 0
    assert evaluation.late_minutes > 0
    optimised = ro.optimise(stops, DEPOT, CONSTRAINTS)
    assert optimised.order[0] == "LATE"
    assert optimised.objective <= evaluation.objective


def test_load_tracking_catches_mid_route_overload() -> None:
    stops = [
        stop("A", 51.51, -0.12, deliver_grams=1000, collect_grams=900000),
        stop("B", 51.52, -0.12, deliver_grams=1000),
    ]
    evaluation = ro.evaluate(stops, DEPOT, CONSTRAINTS)
    assert not evaluation.feasible
    assert any("after A" in violation for violation in evaluation.violations)


def test_two_opt_uncrosses_route() -> None:
    # Square corners visited in crossing order.
    stops = [
        stop("NE", 51.52, -0.10),
        stop("SW", 51.48, -0.14),
        stop("NW", 51.52, -0.14),
        stop("SE", 51.48, -0.10),
    ]
    before = ro.evaluate(stops, DEPOT, CONSTRAINTS)
    after = ro.optimise(stops, DEPOT, CONSTRAINTS)
    assert after.total_distance_km < before.total_distance_km
    assert sorted(after.order) == sorted(before.order)


@pytest.mark.parametrize("seed", range(15))
def test_seeded_optimisation_never_worse(seed: int) -> None:
    rng = random.Random(seed)
    stops = [
        stop(
            f"S-{i}",
            51.5 + rng.uniform(-0.1, 0.1),
            -0.12 + rng.uniform(-0.1, 0.1),
            window_start=rng.choice([None, 360, 480, 600]),
            window_end=rng.choice([None, 720, 900, 1080]),
            deliver_grams=rng.randrange(0, 50000),
            collect_grams=rng.randrange(0, 50000),
        )
        for i in range(rng.randrange(2, 12))
    ]
    before = ro.evaluate(stops, DEPOT, CONSTRAINTS)
    after = ro.optimise(stops, DEPOT, CONSTRAINTS)
    assert sorted(after.order) == sorted(before.order)
    assert after.objective <= before.objective + 1e-9
    assert ro.parse_window("06:30") == 390
    assert ro.parse_window("") is None


def test_route_windows_integration(db: object) -> None:
    from conftest import ACTOR, make_customer, make_item
    from linenloop import contracts, deliveries, routes, sites, vehicles
    from linenloop.db import Database

    assert isinstance(db, Database)
    make_customer(db)
    make_item(db, weight_grams=650)
    sites.add_site(
        db,
        ACTOR,
        "HTL-01",
        "near",
        "Near",
        latitude=51.51,
        longitude=-0.12,
        window_start="06:00",
        window_end="12:00",
    )
    sites.add_site(
        db,
        ACTOR,
        "HTL-01",
        "far",
        "Far",
        latitude=51.65,
        longitude=-0.12,
        window_start="06:00",
        window_end="06:20",
    )
    vehicles.add_vehicle(
        db, ACTOR, "VAN-1", "Sprinter", capacity_grams=500000, capacity_pieces=2000
    )
    for code, site in (("D-NEAR", "near"), ("D-FAR", "far")):
        contracts.add_contract(db, ACTOR, f"C-{code}", "HTL-01", "2027-01-01", site_code=site)
        contracts.set_contract_line(db, ACTOR, f"C-{code}", "SHT-Q", 100)
        contracts.set_contract_status(db, ACTOR, f"C-{code}", "active")
        deliveries.plan_delivery(db, ACTOR, code, f"C-{code}", "2027-02-01")
        deliveries.add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", 10)
    routes.create_route(db, ACTOR, "R-1", "Monday", "2027-02-01", "VAN-1", driver="Jo")
    routes.add_stop(db, ACTOR, "R-1", "D-NEAR")
    routes.add_stop(db, ACTOR, "R-1", "D-FAR")
    result = ro.optimise_route_windows(db, ACTOR, "R-1", apply=False)
    assert result["order"][0] == "D-FAR"
    assert result["feasible"]
    applied = ro.optimise_route_windows(db, ACTOR, "R-1")
    assert applied["applied"]
    assert routes.list_stops(db, "R-1")[0]["delivery_code"] == "D-FAR"
