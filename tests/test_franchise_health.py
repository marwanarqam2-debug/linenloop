"""Doctor checks for franchise: invariants fail, operator states warn."""

from __future__ import annotations

from conftest import table_names
from franchise_seed import ACTOR, agreement, franchisee, network, operating_franchise, statement
from linenloop import franchise_audits as audits
from linenloop.db import Database
from linenloop.health_franchise import franchise_checks


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(c["name"]): c for c in franchise_checks(db, table_names(db))}


def test_healthy_network_all_ok(db: Database) -> None:
    operating_franchise(db)
    statement(db)
    checks = _by_name(db)
    assert len(checks) == 16
    # The statement is due 2027-02-20; arrears warn uses date('now'), so
    # only the invariant (fail) checks are pinned ok here.
    failures = [name for name, c in checks.items() if c["status"] == "fail"]
    assert failures == []


def test_broken_invariants_fail(db: Database) -> None:
    operating_franchise(db)
    statement(db)
    # States the domain refuses to create, inserted raw to prove the
    # doctor catches them (corruption / bad import simulation).
    db.execute("UPDATE royalty_statements SET total_due_cents = total_due_cents + 1")
    db.execute(
        "INSERT INTO marketing_fund_entries (code, kind, amount_cents,"
        " occurred_on, description, actor, created_at) VALUES"
        " ('MF-BAD', 'spend', -99999999, '2027-02-10', 'bad', 'sam', 'now')"
    )
    checks = _by_name(db)
    assert checks["royalty_statement_arithmetic"]["status"] == "fail"
    assert checks["marketing_fund_negative"]["status"] == "fail"


def test_exclusive_overlap_and_double_operator_fail(db: Database) -> None:
    operating_franchise(db)
    franchisee(db, "FR-2")
    agreement(db, "AGR-2", "FR-2")
    territory_id = db.query_one("SELECT id FROM territories WHERE code = 'TER-1'")
    plant_id = db.query_one("SELECT id FROM plants WHERE code = 'PL-1'")
    agreement_id = db.query_one("SELECT id FROM franchise_agreements WHERE code = 'AGR-2'")
    assert territory_id and plant_id and agreement_id
    db.execute(
        "INSERT INTO franchise_territory_grants (code, agreement_id, territory_id,"
        " exclusivity, starts_on, ends_on, created_by, created_at) VALUES"
        " ('GR-BAD', ?, ?, 'shared', '2027-01-01', '2029-12-31', 'sam', 'now')",
        (agreement_id["id"], territory_id["id"]),
    )
    db.execute(
        "INSERT INTO franchise_plant_assignments (code, agreement_id, plant_id,"
        " starts_on, ends_on, created_by, created_at) VALUES"
        " ('AS-BAD', ?, ?, '2027-01-01', '2029-12-31', 'sam', 'now')",
        (agreement_id["id"], plant_id["id"]),
    )
    checks = _by_name(db)
    assert checks["franchise_exclusive_grant_overlap"]["status"] == "fail"
    assert checks["franchise_plant_double_operator"]["status"] == "fail"


def test_warnings_for_critical_findings(db: Database) -> None:
    network(db)
    audits.add_audit(db, ACTOR, "AUD-1", "AGR-1", "safety", "2027-03-01", "insp")
    audits.set_audit_status(db, ACTOR, "AUD-1", "in_progress", "2027-03-01")
    audits.add_finding(db, ACTOR, "F-1", "AUD-1", "critical", "blocked exit", "2027-03-01", 7)
    checks = _by_name(db)
    assert checks["franchise_critical_findings_open"]["status"] == "warn"
    assert checks["marketing_fund_reconciliation"]["status"] == "ok"
    assert checks["shared_allocation_sums"]["status"] == "ok"
