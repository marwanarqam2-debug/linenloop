"""Risk reports: heat map, breaches, currency, control health, doctor."""

from __future__ import annotations

from linenloop.health_risk import risk_health_checks

from conftest import ACTOR
from linenloop import risk_controls as rc
from linenloop import risk_register as rr
from linenloop import risk_reports as rep
from linenloop.db import Database
from test_risk_register import add


def seed(db: Database) -> None:
    add(db, "R-1")  # residual 2x5=10 operational
    add(
        db,
        "R-2",
        category="safety",
        residual_likelihood=5,
        residual_impact=5,
        inherent_likelihood=5,
    )
    add(
        db,
        "R-3",
        category="safety",
        residual_likelihood=1,
        residual_impact=1,
        review_due_on="2027-01-10",
    )
    add(db, "R-4", residual_likelihood=1, residual_impact=2)
    rr.set_risk_status(db, ACTOR, "R-4", "closed")


def test_heat_map_grid_and_bands(db: Database) -> None:
    seed(db)
    result = rep.heat_map(db)
    assert result["total_risks"] == 3  # closed risk excluded
    assert result["bands"] == {"low": 1, "medium": 1, "high": 0, "extreme": 1}
    cells = {(c["likelihood"], c["impact"]): c for c in result["cells"]}  # type: ignore[union-attr]
    assert len(cells) == 25
    assert cells[(5, 5)]["risks"] == 1
    assert cells[(2, 5)]["score"] == 10
    assert cells[(1, 1)]["band"] == "low"
    safety = rep.heat_map(db, "safety")
    assert safety["total_risks"] == 2
    assert safety["category"] == "safety"


def test_appetite_breaches(db: Database) -> None:
    seed(db)
    rr.set_appetite(db, ACTOR, "operational", 9)
    rr.set_appetite(db, ACTOR, "safety", 25)
    rows = rep.appetite_breaches(db)
    assert [(r["code"], r["residual_score"], r["appetite"], r["excess"]) for r in rows] == [
        ("R-1", 10, 9, 1)
    ]
    rr.set_appetite(db, ACTOR, "safety", 12)
    rows = rep.appetite_breaches(db)
    assert [r["code"] for r in rows] == ["R-2", "R-1"]


def test_category_summary(db: Database) -> None:
    seed(db)
    rr.set_appetite(db, ACTOR, "safety", 12)
    rows = {row["category"]: row for row in rep.category_summary(db)}
    assert rows["operational"]["risks"] == 1
    assert rows["safety"]["risks"] == 2
    assert rows["safety"]["avg_residual"] == 13.0
    assert rows["safety"]["max_residual"] == 25
    assert rows["safety"]["breaching"] is True
    assert rows["operational"]["appetite"] is None
    assert rows["operational"]["breaching"] is False


def test_review_currency(db: Database) -> None:
    seed(db)
    rows = rep.review_currency(db, "2027-02-01", within_days=30)
    assert [(r["code"], r["days_until_due"], r["overdue"]) for r in rows] == [("R-3", -22, True)]
    rows = rep.review_currency(db, "2027-02-01", within_days=90)
    assert [r["code"] for r in rows] == ["R-3", "R-1", "R-2"]


def test_control_health(db: Database) -> None:
    seed(db)
    rc.add_control(db, ACTOR, "CTL-1", "R-1", "preventive", "Service", effectiveness=4)
    rc.test_control(db, ACTOR, "CTL-1", "pass", "2027-01-20", "2027-02-20")
    rc.add_control(db, ACTOR, "CTL-2", "R-2", "detective", "Alarm", effectiveness=2)
    rc.test_control(db, ACTOR, "CTL-2", "fail", "2027-01-21")
    health = rep.control_health(db, "2027-03-01")
    assert health["live_risks"] == 3
    assert health["risks_with_active_control"] == 2
    assert health["coverage_percent"] == 66.67
    problems = health["problem_controls"]
    assert [p["code"] for p in problems] == ["CTL-1", "CTL-2"]  # overdue, then failed
    kinds = {(r["status"], r["kind"]): r for r in health["by_status_kind"]}  # type: ignore[union-attr]
    assert kinds[("active", "preventive")]["avg_effectiveness"] == 4.0


def test_health_checks_warn_and_fail(db: Database) -> None:
    seed(db)
    rr.set_appetite(db, ACTOR, "safety", 12)
    tables = {
        str(r["name"]) for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = {c["name"]: c for c in risk_health_checks(db, tables)}
    assert checks["risk_scores_invalid"]["status"] == "ok"
    assert checks["risk_appetite_breaches"]["status"] == "warn"
    assert "1 live risk(s) breach" in checks["risk_appetite_breaches"]["detail"]
    assert checks["compliance_evidence_hashes"]["status"] == "ok"
    # Corrupt a score directly: the domain refuses this state, the doctor must catch it.
    db.execute(
        "UPDATE risk_entries SET residual_likelihood = 5, residual_impact = 5 WHERE code = 'R-3'"
    )
    checks = {c["name"]: c for c in risk_health_checks(db, tables)}
    assert checks["risk_scores_invalid"]["status"] == "fail"
    assert risk_health_checks(db, set()) == []
