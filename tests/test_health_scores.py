"""Health score components, configs, snapshots and trend."""

from __future__ import annotations

import pytest

from conftest import ACTOR, run_delivery, seed_contract_stock
from linenloop import cases, contacts, health_history, health_scores
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def traded(db: Database) -> None:
    seed_contract_stock(db, stock=600, on_site=100)
    run_delivery(db, code="D-1", on="2027-02-01", lines=(("deliver", 100),))
    run_delivery(
        db, code="D-2", on="2027-02-03", lines=(("deliver", 100),), delivered={"SHT-Q": 50}
    )
    contacts.add_contact(db, ACTOR, "HTL-01", "Jo", "operations", "jo@example.com", primary=True)
    contacts.add_contact(db, ACTOR, "HTL-01", "Bea", "billing", "bea@example.com", primary=True)


def test_pure_scoring_and_exclusion() -> None:
    result = health_scores.score_components(
        {"otif": 100, "complaints": 100, "payment": 100, "usage": 100, "engagement": 100},
        dict(health_scores.DEFAULT_WEIGHTS),
    )
    assert (result.score, result.band) == (100, "excellent")
    # OTIF excluded: remaining weights renormalise to 100%.
    result = health_scores.score_components(
        {"otif": None, "complaints": 50, "payment": 50, "usage": 50, "engagement": 50},
        dict(health_scores.DEFAULT_WEIGHTS),
    )
    assert result.score == 50
    assert result.band == "at_risk"
    assert result.components["otif"]["excluded"] == "no data in period"
    assert result.components["complaints"]["effective_weight_bps"] == 2857
    with pytest.raises(StateError, match="no health component"):
        health_scores.score_components(
            {name: None for name in health_scores.COMPONENTS}, dict(health_scores.DEFAULT_WEIGHTS)
        )
    with pytest.raises(ValidationError, match="sum to 10000"):
        health_scores.score_components(
            {"otif": 1, "complaints": 1, "payment": 1, "usage": 1, "engagement": 1},
            {"otif": 1, "complaints": 1, "payment": 1, "usage": 1, "engagement": 1},
        )


def test_config_lifecycle(db: Database) -> None:
    row = health_scores.add_config(db, ACTOR, "CFG-1", "OTIF heavy", 5000, 2000, 1000, 1000, 1000)
    assert row["weights"]["otif"] == 5000
    with pytest.raises(ConflictError, match="already exists"):
        health_scores.add_config(db, ACTOR, "CFG-1", "Again", 5000, 2000, 1000, 1000, 1000)
    with pytest.raises(ValidationError, match="sum to 10000"):
        health_scores.add_config(db, ACTOR, "CFG-2", "Bad", 5000, 1000, 1000, 1000, 999)
    assert health_scores.list_configs(db, status="active")[0]["code"] == "CFG-1"
    health_scores.retire_config(db, ACTOR, "CFG-1")
    with pytest.raises(StateError, match="already retired"):
        health_scores.retire_config(db, ACTOR, "CFG-1")
    with pytest.raises(StateError, match="is retired"):
        health_scores.weights_for(db, "CFG-1")
    code, weights = health_scores.weights_for(db, None)
    assert code == ""
    assert weights == health_scores.DEFAULT_WEIGHTS


def test_compute_health_components(db: Database, traded: None) -> None:
    result = health_scores.compute_health(db, "HTL-01", "2027-02-01", "2027-02-28")
    components = result["components"]
    assert components["otif"]["score"] == 50  # one of two deliveries short
    assert components["complaints"]["score"] == 100
    assert components["payment"]["score"] == 100
    # Usage: 100% completion, 75% fill -> 0.6*100 + 0.4*75 = 90.
    assert components["usage"]["score"] == 90
    # Engagement: 2 primary roles (20) + 2 contacts (10), nothing shared.
    assert components["engagement"]["score"] == 30
    # 50*.3 + 100*.2 + 100*.2 + 90*.15 + 30*.15 = 73
    assert result["score"] == 73
    assert result["band"] == "healthy"
    assert result["facts"]["otif"]["deliveries"] == 2


def test_complaints_drag_health(db: Database, traded: None) -> None:
    cases.open_case(
        db,
        ACTOR,
        "CASE-1",
        "HTL-01",
        "quality",
        "Stained sheets",
        severity="critical",
        opened_at="2027-02-04T09:00",
    )
    cases.open_case(
        db,
        ACTOR,
        "CASE-2",
        "HTL-01",
        "shortage",
        "Short again",
        severity="major",
        opened_at="2027-02-05T09:00",
    )
    result = health_scores.compute_health(db, "HTL-01", "2027-02-01", "2027-02-28")
    # 100 - 25 (critical) - 12 (major) - 5 - 5 (both still open) = 53.
    assert result["components"]["complaints"]["score"] == 53
    assert result["facts"]["complaints"]["still_open"] == 2


def test_explain_output(db: Database, traded: None) -> None:
    result = health_scores.explain_health(db, "HTL-01", "2027-02-01", "2027-02-28")
    assert result["weakest_component"] == "engagement"
    assert "73/100 (healthy)" in result["summary"]
    assert any(line.startswith("otif: 50/100") for line in result["explanation"])
    empty = health_scores.explain_health(db, "HTL-01", "2027-06-01", "2027-06-30")
    assert empty["components"]["otif"]["score"] is None
    assert any("excluded" in line for line in empty["explanation"])


def test_contract_scope_guard(db: Database, traded: None) -> None:
    result = health_scores.compute_health(
        db, "HTL-01", "2027-02-01", "2027-02-28", contract_code="C-1"
    )
    assert result["contract_code"] == "C-1"
    from conftest import make_customer

    make_customer(db, "SPA-01", "Spa", kind="spa")
    with pytest.raises(ConflictError, match="belongs to"):
        health_scores.compute_health(db, "SPA-01", "2027-02-01", "2027-02-28", contract_code="C-1")


def test_snapshot_trend_and_fleet(db: Database, traded: None) -> None:
    first = health_history.snapshot_health(db, ACTOR, "HS-1", "HTL-01", "2027-02-01", "2027-02-28")
    assert first["score"] == 73
    assert first["components"]["otif"]["score"] == 50
    assert first["facts"]["usage"]["delivered"] == 2
    with pytest.raises(ConflictError, match="already exists"):
        health_history.snapshot_health(db, ACTOR, "HS-1", "HTL-01", "2027-02-01", "2027-02-28")
    # March: no deliveries, OTIF/usage excluded, engagement still thin.
    second = health_history.snapshot_health(db, ACTOR, "HS-2", "HTL-01", "2027-03-01", "2027-03-31")
    trend = health_history.health_trend(db, "HTL-01")
    assert [row["code"] for row in trend["snapshots"]] == ["HS-1", "HS-2"]
    assert trend["snapshots"][1]["delta"] == second["score"] - 73
    assert trend["movement"] == second["score"] - 73
    assert health_history.latest_snapshot(db, "HTL-01")["code"] == "HS-2"  # type: ignore[index]
    fleet = health_history.fleet_health(db)
    assert fleet[0]["customer_code"] == "HTL-01"
    assert fleet[0]["snapshot_code"] == "HS-2"
    assert {row["code"] for row in health_history.list_snapshots(db, band="healthy")} >= {"HS-1"}
    with pytest.raises(ValidationError, match="band"):
        health_history.list_snapshots(db, band="great")


def test_trend_insufficient_history(db: Database, traded: None) -> None:
    trend = health_history.health_trend(db, "HTL-01")
    assert trend["direction"] == "insufficient_history"
    assert trend["latest_score"] is None
    assert health_history.latest_snapshot(db, "HTL-01") is None
