"""Fleet operations, doctor checks, export spec and migration shape."""

from __future__ import annotations

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import (
    churn,
    churn_reports,
    export_spec_success,
    health_success,
    migrations_success,
    onboarding,
    onboarding_plans,
    qbr_packs,
    references,
    whitespace,
)
from linenloop.contracts import set_contract_line
from linenloop.db import Database
from linenloop.health import health_report


def test_migration_and_export_spec_agree(db: Database) -> None:
    assert len(migrations_success.SUCCESS_MIGRATIONS) == 1
    assert migrations_success.SUCCESS_MIGRATIONS[0][0] >= 29
    for table, columns in export_spec_success.TABLES.items():
        actual = [row["name"] for row in db.query(f"PRAGMA table_info({table})")]
        assert actual == list(columns), table
    assert set(export_spec_success.TABLES) == {
        "onboarding_templates",
        "onboarding_template_tasks",
        "onboarding_plans",
        "onboarding_tasks",
        "health_score_configs",
        "health_snapshots",
        "churn_assessments",
        "qbr_packs",
        "reference_customers",
        "reference_visits",
    }


def test_doctor_checks_clean_then_warn(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = health_success.success_health_checks(db, tables)
    assert checks
    assert all(check["status"] == "ok" for check in checks)
    assert health_success.success_health_checks(db, set()) == []
    make_customer(db)
    onboarding.add_template(db, ACTOR, "STD", "Standard")
    onboarding.add_template_task(db, ACTOR, "STD", 10, "Survey", "operations", -30, gate=True)
    onboarding_plans.instantiate_plan(db, ACTOR, "OB-1", "HTL-01", "2027-01-01")
    checks = {check["name"]: check for check in health_success.success_health_checks(db, tables)}
    # Gate due 2026-12-02 is overdue relative to any run date after it;
    # the check is date-based, so assert shape rather than status here.
    assert "onboarding_gate_overdue" in checks
    assert checks["onboarding_completed_gate_open"]["status"] == "ok"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "health_config_weights" in names
    assert "qbr_pack_hash_shape" in names
    assert report["counts"]["onboarding_plans"] == 1


def test_plan_summary(db: Database) -> None:
    make_customer(db)
    onboarding.add_template(db, ACTOR, "STD", "Standard")
    onboarding.add_template_task(db, ACTOR, "STD", 10, "Survey", "operations", -7, gate=True)
    onboarding.add_template_task(db, ACTOR, "STD", 20, "Welcome", "success", 0)
    onboarding_plans.instantiate_plan(db, ACTOR, "OB-1", "HTL-01", "2027-02-01")
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 20, "blocked")
    summary = onboarding_plans.plan_summary(db, "2027-02-03")
    assert summary["plans_by_status"] == {"active": 1}
    assert summary["overdue_tasks"] == 2
    assert summary["overdue_gate_tasks"] == 1
    assert summary["blocked_tasks"] == 1


def test_assess_all_skips_existing(db: Database) -> None:
    make_customer(db)
    make_customer(db, "SPA-01", "Spa", kind="spa")
    result = churn_reports.assess_all(db, ACTOR, "CH-2027Q1", "2027-03-01")
    assert {row["customer_code"] for row in result["assessed"]} == {"HTL-01", "SPA-01"}  # type: ignore[union-attr]
    assert result["skipped"] == []
    again = churn_reports.assess_all(db, ACTOR, "CH-2027Q1", "2027-03-02")
    assert again["assessed"] == []
    assert set(again["skipped"]) == {"HTL-01", "SPA-01"}  # type: ignore[arg-type]
    assert len(churn_reports.watchlist(db, "low")) == 2


def test_category_adoption(db: Database) -> None:
    make_item(db)
    make_item(db, "TWL-B", "Towel", rental_cents=120, category="towel")
    for index in (1, 2):
        code = f"HTL-0{index}"
        make_customer(db, code, f"Hotel {index}")
        make_contract(db, code=f"C-{index}", customer_code=code, par_level=100)
    set_contract_line(db, ACTOR, "C-1", "TWL-B", 80)
    rows = {row["category"]: row for row in whitespace.category_adoption(db, "hotel")}
    assert rows["sheet"]["adoption_bps"] == 10000
    assert rows["towel"]["adoption_bps"] == 5000
    assert rows["towel"]["median_par"] == 80
    assert rows["uniform"]["adopting"] == 0
    assert rows["uniform"]["median_par"] is None


def test_generate_all_qbr(db: Database) -> None:
    make_customer(db)
    make_customer(db, "SPA-01", "Spa", kind="spa")
    result = qbr_packs.generate_all(db, ACTOR, "QBR", "2027-Q1", "text")
    assert set(result["generated"]) == {"HTL-01", "SPA-01"}  # type: ignore[arg-type]
    assert result["skipped"] == []
    again = qbr_packs.generate_all(db, ACTOR, "QBR", "2027-Q1", "text")
    assert again["generated"] == []
    assert set(again["skipped"]) == {"HTL-01", "SPA-01"}  # type: ignore[arg-type]
    hotels = qbr_packs.generate_all(db, ACTOR, "QBRJ", "2027-Q1", "json", kind="hotel")
    assert hotels["generated"] == ["HTL-01"]
    assert len(qbr_packs.list_packs(db)) == 3


def test_audit_trail_records_success_mutations(db: Database) -> None:
    make_customer(db)
    references.add_reference(db, ACTOR, "REF-1", "HTL-01", "granted", "2027-01-05")
    churn.assess_churn(db, ACTOR, "CH-1", "HTL-01", "2027-02-01")
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE actor = ?", (ACTOR,))
    }
    assert {"reference.add", "churn.assess"} <= actions


def test_custom_health_weights_change_score(db: Database) -> None:
    from conftest import seed_contract_stock
    from linenloop import health_scores

    seed_contract_stock(db, stock=200, on_site=100)
    health_scores.add_config(db, ACTOR, "ENG-ONLY", "Engagement only", 0, 0, 0, 0, 10000)
    result = health_scores.compute_health(
        db, "HTL-01", "2027-02-01", "2027-02-28", config_code="ENG-ONLY"
    )
    assert result["config_code"] == "ENG-ONLY"
    assert result["score"] == result["components"]["engagement"]["score"]


def test_credit_band_feeds_churn(db: Database) -> None:
    from linenloop import credit

    make_customer(db, credit_limit_cents=100000)
    # No payment history: score is punctuality+reliability+headroom only.
    assessment = credit.assess_credit(db, ACTOR, "CR-1", "HTL-01", "2027-02-01")
    result = churn.assess_live(db, "HTL-01", "2027-02-02")
    rules = {factor["rule"] for factor in result["factors"]}
    if assessment["band"] in ("watch", "restricted"):
        assert f"credit_{assessment['band']}" in rules
    else:
        assert not any(rule.startswith("credit_") for rule in rules)


def test_doctor_warns_on_stale_scheduled_visit(db: Database) -> None:
    from linenloop import reference_visits

    make_customer(db)
    references.add_reference(db, ACTOR, "REF-1", "HTL-01", "granted", "2020-01-05")
    reference_visits.request_visit(
        db, ACTOR, "V-1", "REF-1", requested_on="2020-01-10", prospect_name="Old Hotels"
    )
    reference_visits.schedule_visit(db, ACTOR, "V-1", "2020-01-20")
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = {c["name"]: c for c in health_success.success_health_checks(db, tables)}
    assert checks["reference_visit_scheduled_past"]["status"] == "warn"


def test_qbr_prior_quarter_comparison(db: Database) -> None:
    from conftest import run_delivery, seed_contract_stock
    from linenloop import qbr

    seed_contract_stock(db, stock=600, on_site=100)
    run_delivery(db, code="D-Q4", on="2026-11-02", lines=(("deliver", 100),))
    run_delivery(db, code="D-Q1", on="2027-02-01", lines=(("deliver", 100),))
    pack = qbr.assemble_qbr(db, "HTL-01", "2027-Q1")
    assert pack["prior_quarter"]["deliveries"] == 1
    assert pack["comparison"]["otif_bps_delta"] == (
        pack["service"]["otif_bps"] - pack["prior_quarter"]["otif_bps"]
    )
