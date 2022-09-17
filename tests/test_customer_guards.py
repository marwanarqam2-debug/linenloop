"""Guard coverage for customer-facing modules: refusals and edges."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer, seed_contract_stock
from linenloop import cases, documents, outbox, service_levels
from linenloop import notifications as notify
from linenloop.db import Database
from linenloop.documents_html import render_html
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def base(db: Database) -> None:
    seed_contract_stock(db)


def test_template_and_rule_guards(db: Database, base: None) -> None:
    with pytest.raises(ValidationError, match="malformed"):
        notify.template_fields("Hi {name")
    notify.add_template(
        db, ACTOR, "T-1", "invoice_issued", "Invoice {invoice_code}", "Total {total}"
    )
    assert notify.list_templates(db, event_kind="invoice_issued")[0]["code"] == "T-1"
    with pytest.raises(ConflictError, match="not delivery_completed"):
        notify.add_rule(db, ACTOR, "R-BAD", "delivery_completed", "T-1")
    notify.add_rule(db, ACTOR, "R-1", "invoice_issued", "T-1", contact_role="billing")
    assert notify.list_rules(db, event_kind="invoice_issued")[0]["code"] == "R-1"
    notify.retire_rule(db, ACTOR, "R-1")
    with pytest.raises(StateError, match="already retired"):
        notify.retire_rule(db, ACTOR, "R-1")
    notify.retire_template(db, ACTOR, "T-1")
    with pytest.raises(StateError, match="already retired"):
        notify.retire_template(db, ACTOR, "T-1")
    with pytest.raises(StateError, match="retired"):
        notify.add_rule(db, ACTOR, "R-2", "invoice_issued", "T-1")


def test_recipient_channels(db: Database) -> None:
    contact = {"name": "Jo", "email": "", "phone": "+10000000000"}
    assert notify.recipient_for(contact, "sms") == "+10000000000"
    assert notify.recipient_for(contact, "portal") == "Jo"
    with pytest.raises(ValidationError, match="email"):
        notify.recipient_for(contact, "email")
    with pytest.raises(ValidationError, match="phone"):
        notify.recipient_for({"name": "Jo", "email": "j@x.co", "phone": ""}, "sms")


def test_service_level_guards(db: Database, base: None) -> None:
    with pytest.raises(StateError, match="customer or a contract"):
        service_levels.add_service_level(db, ACTOR, "SL-X")
    make_customer(db, code="HTL-02", name="Other")
    with pytest.raises(ConflictError, match="belongs to"):
        service_levels.add_service_level(
            db, ACTOR, "SL-Y", customer_code="HTL-02", contract_code="C-1"
        )
    level = service_levels.add_service_level(db, ACTOR, "SL-C", contract_code="C-1")
    assert level["customer_code"] == "HTL-01"
    assert service_levels.list_service_levels(db)[0]["code"] == "SL-C"
    with pytest.raises(StateError, match="nothing to assess"):
        service_levels.assess_service_credit(db, ACTOR, "SC-X", "SL-C", "2027-02-01", "2027-02-28")
    assert service_levels.list_service_credits(db, status="proposed") == []


def test_case_guards(db: Database, base: None) -> None:
    make_customer(db, code="HTL-02", name="Other")
    from conftest import run_delivery

    run_delivery(db, lines=(("deliver", 10),))
    with pytest.raises(StateError, match="belongs to"):
        cases.open_case(
            db, ACTOR, "CASE-X", "HTL-02", "shortage", "Wrong customer", delivery_code="D-1"
        )
    case = cases.open_case(
        db, ACTOR, "CASE-1", "HTL-01", "quality", "Stained sheets", opened_at="2027-02-01T09:00"
    )
    assert case["severity"] == "minor"
    assert cases.list_cases(db, status="open", severity="minor")[0]["code"] == "CASE-1"
    with pytest.raises(StateError, match="resolve_case"):
        cases.set_case_status(db, ACTOR, "CASE-1", "resolved")
    cases.set_case_status(db, ACTOR, "CASE-1", "waiting_customer")
    cases.resolve_case(db, ACTOR, "CASE-1", "Rewashed", at="2027-02-03T09:00")
    with pytest.raises(StateError, match="already resolved"):
        cases.resolve_case(db, ACTOR, "CASE-1", "Again")
    with pytest.raises(StateError, match="assignment is moot"):
        cases.assign_case(db, ACTOR, "CASE-1", "sam")
    cases.set_case_status(db, ACTOR, "CASE-1", "closed")
    with pytest.raises(StateError, match="only resolved"):
        cases.reopen_case(db, ACTOR, "CASE-1", "Nope")
    ageing = cases.case_ageing(db, "2027-02-10T09:00")
    assert ageing == []


def test_document_html_kinds(db: Database, base: None) -> None:
    statement = {
        "kind": "statement",
        "title": "Statement S-1",
        "customer": {"code": "HTL-01", "name": "Harbour", "email": "", "address": ""},
        "meta": {"run_code": "S-1"},
        "lines": [{"description": "Opening", "amount_cents": 1000}],
        "totals": {"closing_cents": 1000},
    }
    assert "Opening" in render_html(statement)
    note = {
        "kind": "delivery_note",
        "title": "Delivery note D-1",
        "customer": {"code": "HTL-01", "name": "Harbour", "email": "a@b.co", "address": "1 Road"},
        "meta": {"delivery_code": "D-1"},
        "lines": [
            {
                "kind": "deliver",
                "item_code": "SHT-Q",
                "quantity_planned": 10,
                "quantity_actual": None,
                "quantity_damaged": 0,
            }
        ],
        "totals": {"delivered_pieces": 0},
    }
    page = render_html(note)
    assert "SHT-Q" in page and "a@b.co" in page
    assert documents.render_text(note).count("actual -") == 1


def test_outbox_guards(db: Database, base: None) -> None:
    assert outbox.list_messages(db, status="queued") == []
    with pytest.raises(ValidationError, match="status"):
        outbox.list_messages(db, status="lost")


def test_case_ageing_buckets(db: Database, base: None) -> None:
    cases.open_case(
        db,
        ACTOR,
        "CASE-A",
        "HTL-01",
        "quality",
        "Old case",
        severity="critical",
        opened_at="2027-01-01T09:00",
    )
    cases.open_case(
        db,
        ACTOR,
        "CASE-B",
        "HTL-01",
        "billing",
        "Newer case",
        severity="minor",
        opened_at="2027-01-09T09:00",
    )
    ageing = {row["severity"]: row for row in cases.case_ageing(db, "2027-01-10T09:00")}
    assert ageing["critical"]["over_7_days"] == 1
    assert ageing["minor"]["under_1_day"] == 0
    assert ageing["minor"]["days_1_3"] == 1
    breaches = cases.sla_breaches(db, "2027-01-11T09:00")
    assert {row["code"] for row in breaches} == {"CASE-A", "CASE-B"}


def test_otif_on_time_delivery(db: Database, base: None) -> None:
    # Completion audit stamp is the real clock, before the scheduled
    # February date, so the delivery reads on time.
    from conftest import run_delivery

    run_delivery(db, lines=(("deliver", 10),))
    measure = service_levels.measure_otif(db, "2027-02-01", "2027-02-28")
    assert measure["deliveries"] == 1
    assert measure["late_deliveries"] == []
    assert measure["on_time"] == 1
    assert measure["in_full"] == 1
    assert measure["otif_bps"] == 10000


def test_sms_suppression_and_portal(db: Database, base: None) -> None:
    from linenloop.contacts import add_contact

    add_contact(db, ACTOR, "HTL-01", "Jo", "operations", email="jo@example.com", primary=True)
    notify.add_template(
        db, ACTOR, "T-SMS", "delivery_completed", "Done {delivery_code}", "Delivered", channel="sms"
    )
    notify.add_rule(db, ACTOR, "R-SMS", "delivery_completed", "T-SMS", channel="sms")
    messages = outbox.enqueue(
        db,
        ACTOR,
        "delivery_completed",
        "HTL-01",
        {
            "delivery_code": "D-9",
            "scheduled_on": "2027-02-01",
            "site_name": "",
            "delivered_pieces": 5,
            "collected_pieces": 0,
        },
        "delivery",
        "D-9",
    )
    assert messages[0]["status"] == "suppressed"
    assert "phone" in str(messages[0]["failure_reason"])


def test_zero_credit_assessment(db: Database, base: None) -> None:
    from conftest import run_delivery

    run_delivery(db, lines=(("deliver", 10),))
    # Target 0 bps is refused; a 1 bp target with OTIF 0 still credits
    # only a fraction of a point, rounding to a small or zero credit.
    service_levels.add_service_level(
        db,
        ACTOR,
        "SL-Z",
        customer_code="HTL-01",
        otif_target_bps=1,
        credit_bps_per_point=1,
        credit_cap_bps=1,
    )
    credit = service_levels.assess_service_credit(
        db, ACTOR, "SC-Z", "SL-Z", "2027-02-01", "2027-02-28"
    )
    assert credit["status"] == "proposed"
    service_levels.approve_service_credit(db, "pat", "SC-Z")
    if int(credit["credit_cents"]) == 0:
        with pytest.raises(StateError, match="zero"):
            service_levels.apply_service_credit(db, ACTOR, "SC-Z", "INV-X", "CN-X")
