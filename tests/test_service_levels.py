"""OTIF measurement, service credits, and case SLA behaviour."""

from __future__ import annotations

import pytest

from conftest import ACTOR, run_delivery, seed_contract_stock
from linenloop import cases, service_levels
from linenloop.billing import generate_invoice
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError
from linenloop.invoice_lifecycle import issue_invoice


@pytest.fixture()
def traded(db: Database) -> None:
    seed_contract_stock(db, stock=600, on_site=100)
    run_delivery(db, code="D-1", on="2027-02-01", lines=(("deliver", 100),))
    run_delivery(
        db, code="D-2", on="2027-02-03", lines=(("deliver", 100),), delivered={"SHT-Q": 90}
    )
    run_delivery(db, code="D-3", on="2027-02-05", lines=(("deliver", 100),))
    run_delivery(db, code="D-4", on="2027-02-08", lines=(("deliver", 100),))
    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-02-01", "2027-02-28")
    issue_invoice(db, ACTOR, "INV-1", "2027-03-01")


def test_otif_measurement(db: Database, traded: None) -> None:
    measure = service_levels.measure_otif(db, "2027-02-01", "2027-02-28", customer_code="HTL-01")
    assert measure["deliveries"] == 4
    assert measure["in_full"] == 3
    assert measure["otif_bps"] == 7500
    assert measure["short_deliveries"] == ["D-2"]
    assert measure["fill_rate_bps"] == 9750
    empty = service_levels.measure_otif(db, "2027-03-01", "2027-03-31")
    assert empty["otif_bps"] is None
    by_customer = service_levels.otif_by_customer(db, "2027-02-01", "2027-02-28")
    assert by_customer[0]["deliveries"] == 4
    assert by_customer[0]["in_full"] == 3


def test_service_credit_lifecycle(db: Database, traded: None) -> None:
    service_levels.add_service_level(
        db,
        ACTOR,
        "SL-1",
        customer_code="HTL-01",
        otif_target_bps=9500,
        credit_bps_per_point=100,
        credit_cap_bps=1000,
    )
    credit = service_levels.assess_service_credit(
        db, ACTOR, "SC-1", "SL-1", "2027-02-01", "2027-02-28"
    )
    # 20 points below target x 100 bps = 2000 bps, capped at 1000 bps.
    assert credit["otif_bps"] == 7500
    assert credit["credit_cents"] == int(credit["base_cents"]) // 10
    assert int(credit["credit_cents"]) > 0
    with pytest.raises(ConflictError, match="already assessed"):
        service_levels.assess_service_credit(db, ACTOR, "SC-2", "SL-1", "2027-02-01", "2027-02-28")
    with pytest.raises(StateError, match="own service credit"):
        service_levels.approve_service_credit(db, ACTOR, "SC-1")
    service_levels.approve_service_credit(db, "pat", "SC-1")
    applied = service_levels.apply_service_credit(db, ACTOR, "SC-1", "INV-1", "CN-SL-1")
    assert applied["status"] == "applied"
    assert applied["credit_note_code"] == "CN-SL-1"


def test_case_sla_lifecycle(db: Database, traded: None) -> None:
    case = cases.open_case(
        db,
        ACTOR,
        "CASE-1",
        "HTL-01",
        "shortage",
        "Ten sheets short",
        severity="major",
        delivery_code="D-2",
        opened_at="2027-02-03T12:00",
    )
    assert case["first_response_due"] == "2027-02-03T20:00:00"
    assert case["resolution_due"] == "2027-02-06T12:00:00"
    breaches = cases.sla_breaches(db, "2027-02-04T12:00")
    assert breaches[0]["breach"] == "response_overdue"
    cases.assign_case(db, ACTOR, "CASE-1", "sam")
    responded = cases.respond_case(db, ACTOR, "CASE-1", "Looking into it", at="2027-02-04T13:00")
    assert responded["status"] == "investigating"
    with pytest.raises(StateError, match="root cause"):
        cases.resolve_case(db, ACTOR, "CASE-1", "Credited the shortage")
    resolved = cases.resolve_case(
        db,
        ACTOR,
        "CASE-1",
        "Credited the shortage",
        root_cause="Picker miscount at cage 3",
        at="2027-02-05T12:00",
    )
    assert resolved["status"] == "resolved"
    events = [row["event_kind"] for row in cases.case_events(db, "CASE-1")]
    assert events == ["opened", "assigned", "response", "resolved"]
    # The late first response stays on the record.
    breaches = cases.sla_breaches(db, "2027-02-10T12:00")
    assert breaches[0]["breach"] == "response_late"
    reopened = cases.reopen_case(db, ACTOR, "CASE-1", "Short again on D-3")
    assert reopened["status"] == "investigating"
    summary = cases.case_summary(db, "2027-02-01", "2027-02-28")
    assert summary[0]["cases"] == 1


def test_case_validation(db: Database, traded: None) -> None:
    from linenloop.errors import ValidationError

    with pytest.raises(ValidationError, match="severity"):
        cases.open_case(db, ACTOR, "CASE-9", "HTL-01", "billing", "Bad severity", severity="huge")
    assert cases.case_ageing(db, "2027-02-10T12:00") == []
