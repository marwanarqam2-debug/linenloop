"""Portfolio snapshots, recommendations, scenarios, overview."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import market_overview, market_portfolio, market_portfolio_analysis, market_scenarios
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from market_seed import finalised_snapshot, market_world


def test_finalise_reconciles_and_recommends(db: Database) -> None:
    market_world(db)
    finalised_snapshot(db)
    snapshot = market_portfolio.get_snapshot(db, "PF-1")
    assert snapshot["contract_count"] == 3
    assert snapshot["revenue_cents"] == 2100000
    assert snapshot["cost_cents"] == 1770000
    assert snapshot["margin_cents"] == 330000
    # 330000/2100000 floored to bps is 1571, never flattered to 1572.
    assert snapshot["margin_bps"] == 1571
    assert snapshot["committed_pieces"] == 14000
    assert snapshot["utilisation_bps"] == 7000
    lines = {row["contract_code"]: row for row in snapshot["lines"]}
    assert lines["C-1"]["margin_bps"] == 2500
    assert lines["C-1"]["recommendation"] == "review"
    assert lines["C-2"]["margin_bps"] == 1000
    assert lines["C-2"]["recommendation"] == "renegotiate"
    assert lines["C-3"]["margin_bps"] == -1000
    assert lines["C-3"]["recommendation"] == "exit"
    shares = [row["capacity_share_bps"] for row in snapshot["lines"]]
    assert sum(shares) == 10000


def test_capacity_shares_largest_remainder(db: Database) -> None:
    market_world(db)
    market_portfolio.create_snapshot(
        db, ACTOR, "PF-1", "2027-06-01", "2027-04-01", "2027-06-30", 10
    )
    for contract in ("C-1", "C-2", "C-3"):
        market_portfolio.add_line(db, ACTOR, "PF-1", contract, 10000, 5000, 1)
    snapshot = market_portfolio.finalise_snapshot(db, ACTOR, "PF-1", "2027-07-01")
    shares = {row["contract_code"]: row["capacity_share_bps"] for row in snapshot["lines"]}
    # Thirds of 10000: the leftover point goes to the first key.
    assert shares == {"C-1": 3334, "C-2": 3333, "C-3": 3333}


def test_renew_recommendation_inside_window(db: Database) -> None:
    market_world(db)
    market_portfolio.create_snapshot(
        db,
        ACTOR,
        "PF-1",
        "2027-06-01",
        "2027-04-01",
        "2027-06-30",
        20000,
        renewal_window_days=90,
    )
    # C-3 ends 2027-08-15, inside 90 days of 2027-06-01, and is healthy here.
    market_portfolio.add_line(db, ACTOR, "PF-1", "C-3", 300000, 200000, 2000)
    snapshot = market_portfolio.finalise_snapshot(db, ACTOR, "PF-1", "2027-07-01")
    line = snapshot["lines"][0]
    assert line["recommendation"] == "renew"
    assert "2027-08-15" in line["reason"]


def test_over_committed_portfolio_refused(db: Database) -> None:
    market_world(db)
    market_portfolio.create_snapshot(
        db, ACTOR, "PF-1", "2027-06-01", "2027-04-01", "2027-06-30", 5000
    )
    market_portfolio.add_line(db, ACTOR, "PF-1", "C-1", 100000, 50000, 6000)
    with pytest.raises(ConflictError, match="over-allocation refused"):
        market_portfolio.finalise_snapshot(db, ACTOR, "PF-1", "2027-07-01")
    assert market_portfolio.get_snapshot(db, "PF-1")["status"] == "draft"


def test_line_guards(db: Database) -> None:
    market_world(db)
    market_portfolio.create_snapshot(
        db, ACTOR, "PF-1", "2027-06-01", "2027-04-01", "2027-06-30", 5000
    )
    with pytest.raises(StateError, match="no lines"):
        market_portfolio.finalise_snapshot(db, ACTOR, "PF-1", "2027-07-01")
    market_portfolio.add_line(db, ACTOR, "PF-1", "C-1", 100000, 50000, 100)
    with pytest.raises(ConflictError, match="already has a line"):
        market_portfolio.add_line(db, ACTOR, "PF-1", "C-1", 100000, 50000, 100)
    with pytest.raises(ValidationError):
        market_portfolio.add_line(db, ACTOR, "PF-1", "C-2", 0, 50000, 100)
    market_portfolio.finalise_snapshot(db, ACTOR, "PF-1", "2027-07-01")
    with pytest.raises(StateError, match="lines need a draft"):
        market_portfolio.add_line(db, ACTOR, "PF-1", "C-2", 100000, 50000, 100)


def test_analyse_bands_and_concentration(db: Database) -> None:
    market_world(db)
    finalised_snapshot(db)
    analysis = market_portfolio_analysis.analyse_portfolio(db, "PF-1")
    assert analysis["contracts"] == 3
    assert analysis["top_customer_code"] == "HTL-01"
    # 1,200,000 of 2,100,000 revenue is 5714 bps: concentrated.
    assert analysis["top_customer_share_bps"] == 5714
    assert analysis["concentrated"] is True
    bands = {row["band"]: row["contracts"] for row in analysis["bands"]}
    assert bands == {"negative": 1, "below_target": 1, "at_or_above_target": 1}
    recommendations = {
        row["recommendation"]: row["contracts"] for row in analysis["recommendations"]
    }
    assert recommendations == {"exit": 1, "renegotiate": 1, "review": 1}


def test_renewal_candidates_sorted_by_margin(db: Database) -> None:
    market_world(db)
    finalised_snapshot(db)
    candidates = market_portfolio_analysis.renewal_candidates(db, "PF-1")
    assert [row["contract_code"] for row in candidates] == ["C-3", "C-2"]
    assert [row["recommendation"] for row in candidates] == ["exit", "renegotiate"]


def test_scenario_projection_exact(db: Database) -> None:
    market_world(db)
    market_portfolio.create_snapshot(
        db, ACTOR, "PF-1", "2027-06-01", "2027-04-01", "2027-06-30", 20000
    )
    market_portfolio.add_line(db, ACTOR, "PF-1", "C-1", 100000, 70000, 1000)
    market_portfolio.finalise_snapshot(db, ACTOR, "PF-1", "2027-07-01")
    market_scenarios.create_scenario(
        db,
        ACTOR,
        "SC-1",
        "PF-1",
        "Up",
        price_delta_bps=500,
        volume_delta_bps=1000,
        cost_delta_bps=200,
    )
    evaluated = market_scenarios.evaluate_scenario(db, ACTOR, "SC-1", "2027-07-02")
    # Revenue 100000*1.05*1.10 = 115500; cost 70000*1.02*1.10 = 78540.
    assert evaluated["projected_revenue_cents"] == 115500
    assert evaluated["projected_cost_cents"] == 78540
    assert evaluated["projected_margin_cents"] == 36960
    assert evaluated["delta_margin_cents"] == 6960
    with pytest.raises(StateError, match="not draft"):
        market_scenarios.evaluate_scenario(db, ACTOR, "SC-1", "2027-07-03")


def test_scenario_drops_below_threshold_and_compares(db: Database) -> None:
    market_world(db)
    finalised_snapshot(db)
    market_scenarios.create_scenario(db, ACTOR, "SC-BASE", "PF-1", "Base")
    market_scenarios.create_scenario(
        db,
        ACTOR,
        "SC-UP",
        "PF-1",
        "Up and exit",
        price_delta_bps=500,
        drop_below_margin_bps=0,
    )
    base = market_scenarios.evaluate_scenario(db, ACTOR, "SC-BASE", "2027-07-02")
    assert base["projected_margin_cents"] == 330000
    assert base["kept_contracts"] == 3
    up = market_scenarios.evaluate_scenario(db, ACTOR, "SC-UP", "2027-07-02")
    # Dropping C-3: revenue (1200000+600000)*1.05, cost 900000+540000.
    assert up["kept_contracts"] == 2
    assert up["dropped_contracts"] == 1
    assert up["projected_revenue_cents"] == 1890000
    assert up["projected_cost_cents"] == 1440000
    assert up["projected_margin_cents"] == 450000
    compared = market_scenarios.compare_scenarios(db, "SC-BASE", "SC-UP")
    assert compared["margin_delta_cents"] == 120000
    assert compared["winner_code"] == "SC-UP"


def test_scenario_guards(db: Database) -> None:
    market_world(db)
    market_portfolio.create_snapshot(
        db, ACTOR, "PF-1", "2027-06-01", "2027-04-01", "2027-06-30", 20000
    )
    with pytest.raises(StateError, match="finalised snapshot"):
        market_scenarios.create_scenario(db, ACTOR, "SC-1", "PF-1", "Early")
    finalised_snapshot(db, "PF-2")
    market_scenarios.create_scenario(db, ACTOR, "SC-1", "PF-2", "One")
    with pytest.raises(StateError, match="evaluate it before comparing"):
        market_scenarios.compare_scenarios(db, "SC-1", "SC-1")
    with pytest.raises(ValidationError):
        market_scenarios.create_scenario(db, ACTOR, "SC-2", "PF-2", "Wild", price_delta_bps=-9500)


def test_overview_flags_stranded_lots(db: Database) -> None:
    from linenloop import market_bids
    from market_seed import bid, open_lot

    market_world(db)
    finalised_snapshot(db)
    overview = market_overview.market_overview(db, "2027-06-01")
    assert overview["ready"] is True
    assert overview["latest_snapshot_code"] == "PF-1"
    assert overview["latest_margin_bps"] == 1571
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 100, 260)
    stranded = market_overview.market_overview(db, "2027-06-02")
    assert stranded["open_lots_past_slot"] == 1
    assert stranded["ready"] is False
    market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-06-02")
    unsettled = market_overview.market_overview(db, "2027-06-02")
    assert unsettled["cleared_unsettled_lots"] == 1
    assert unsettled["ready"] is False
