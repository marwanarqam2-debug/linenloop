"""Notification templates, rules, outbox lifecycle and generators."""

from __future__ import annotations

import pytest

from conftest import ACTOR, run_delivery, seed_contract_stock
from linenloop import notifications as notify
from linenloop import outbox
from linenloop.contacts import add_contact
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def ready(db: Database) -> None:
    seed_contract_stock(db)
    add_contact(db, ACTOR, "HTL-01", "Jo", "operations", email="jo@example.com", primary=True)
    add_contact(db, ACTOR, "HTL-01", "Bea", "billing", email="bea@example.com", primary=True)
    notify.add_template(
        db,
        ACTOR,
        "DEL-DONE",
        "delivery_completed",
        "Delivery {delivery_code} complete",
        "Hello {customer_name}, {delivered_pieces} pieces delivered.",
    )
    notify.add_template(
        db,
        ACTOR,
        "DEL-SHORT",
        "delivery_shortage",
        "Shortage on {delivery_code}",
        "{shortage_pieces} x {item_code} short for {customer_name}.",
    )
    notify.add_template(
        db,
        ACTOR,
        "INV-ISSUED",
        "invoice_issued",
        "Invoice {invoice_code}",
        "Total {total} due {due_on}.",
    )
    notify.add_template(
        db,
        ACTOR,
        "INV-OVERDUE",
        "invoice_overdue",
        "Invoice {invoice_code} overdue",
        "{balance} is {days_overdue} days overdue.",
    )
    notify.add_rule(db, ACTOR, "R-DEL", "delivery_completed", "DEL-DONE")
    notify.add_rule(db, ACTOR, "R-SHORT", "delivery_shortage", "DEL-SHORT")
    notify.add_rule(db, ACTOR, "R-INV", "invoice_issued", "INV-ISSUED", contact_role="billing")
    notify.add_rule(db, ACTOR, "R-OVER", "invoice_overdue", "INV-OVERDUE", contact_role="billing")


def test_template_field_validation(db: Database) -> None:
    with pytest.raises(ValidationError, match="cannot supply"):
        notify.add_template(db, ACTOR, "BAD", "invoice_issued", "Hi {nope}", "body")
    with pytest.raises(ValidationError, match="plain field"):
        notify.add_template(db, ACTOR, "BAD2", "invoice_issued", "Hi {total:>10}", "body")
    assert notify.template_fields("{a} and {b} and {a}") == ("a", "b")
    with pytest.raises(ValidationError, match="needs values"):
        notify.render_template("Hi {name}", {})


def test_rule_clash_and_customer_override(db: Database, ready: None) -> None:
    with pytest.raises(ConflictError, match="already covers"):
        notify.add_rule(db, ACTOR, "R-DEL-2", "delivery_completed", "DEL-DONE")
    notify.add_template(
        db,
        ACTOR,
        "DEL-DONE-HTL",
        "delivery_completed",
        "Your delivery {delivery_code}",
        "Done, {customer_name}.",
    )
    notify.add_rule(
        db, ACTOR, "R-DEL-HTL", "delivery_completed", "DEL-DONE-HTL", customer_code="HTL-01"
    )
    customer = db.query_one("SELECT id FROM customers WHERE code = 'HTL-01'")
    assert customer is not None
    rules = notify.rules_for(db, "delivery_completed", int(customer["id"]))
    assert [rule["code"] for rule in rules] == ["R-DEL-HTL"]


def test_delivery_notifications_and_dedupe(db: Database, ready: None) -> None:
    run_delivery(db, lines=(("deliver", 100),), delivered={"SHT-Q": 92})
    messages = outbox.notify_delivery(db, ACTOR, "D-1")
    kinds = sorted(str(m["event_kind"]) for m in messages)
    assert kinds == ["delivery_completed", "delivery_shortage"]
    short = next(m for m in messages if m["event_kind"] == "delivery_shortage")
    assert "8 x SHT-Q short" in str(short["body"])
    assert short["recipient"] == "jo@example.com"
    again = outbox.notify_delivery(db, ACTOR, "D-1")
    assert [m["code"] for m in again] == [m["code"] for m in messages]
    assert len(outbox.list_messages(db)) == 2


def test_suppressed_without_contact(db: Database, ready: None) -> None:
    notify.add_template(
        db, ACTOR, "CASE-OPEN", "case_opened", "Case {case_code}", "{subject} for {customer_name}"
    )
    notify.add_rule(db, ACTOR, "R-CASE", "case_opened", "CASE-OPEN", contact_role="housekeeping")
    messages = outbox.enqueue(
        db,
        ACTOR,
        "case_opened",
        "HTL-01",
        {"case_code": "CASE-1", "subject": "Stains", "resolution_due": "2027-01-10"},
        "case",
        "CASE-1",
    )
    assert messages[0]["status"] == "suppressed"
    assert "housekeeping" in str(messages[0]["failure_reason"])


def test_outbox_retry_lifecycle(db: Database, ready: None) -> None:
    run_delivery(db, lines=(("deliver", 100),))
    message = outbox.notify_delivery(db, ACTOR, "D-1")[0]
    code = str(message["code"])
    failed = outbox.mark_failed(db, ACTOR, code, "smtp timeout")
    assert failed["status"] == "failed" and failed["attempts"] == 1
    outbox.mark_failed(db, ACTOR, code, "smtp timeout")
    dead = outbox.mark_failed(db, ACTOR, code, "smtp timeout")
    assert dead["status"] == "dead"
    with pytest.raises(StateError):
        outbox.mark_sent(db, ACTOR, code)
    outbox.requeue(db, ACTOR, code)
    sent = outbox.mark_sent(db, ACTOR, code, sent_at="2027-02-02T09:00")
    assert sent["status"] == "sent" and sent["sent_at"]
    summary = {(r["status"], r["channel"]): r["messages"] for r in outbox.outbox_summary(db)}
    assert summary[("sent", "email")] == 1


def test_invoice_and_overdue_notifications(db: Database, ready: None) -> None:
    from linenloop.billing import generate_invoice
    from linenloop.invoice_lifecycle import issue_invoice

    run_delivery(db, lines=(("deliver", 100),))
    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-02-01", "2027-02-28")
    with pytest.raises(StateError, match="at issue"):
        outbox.notify_invoice(db, ACTOR, "INV-1")
    issue_invoice(db, ACTOR, "INV-1", "2027-03-01")
    messages = outbox.notify_invoice(db, ACTOR, "INV-1")
    assert messages[0]["recipient"] == "bea@example.com"
    assert "Invoice INV-1" in str(messages[0]["subject"])
    overdue = outbox.notify_overdue(db, ACTOR, "2027-05-01")
    assert len(overdue) == 1
    assert "days overdue" in str(overdue[0]["body"])
    # Same-day rerun queues nothing new; next week reminds again.
    assert outbox.notify_overdue(db, ACTOR, "2027-05-01")[0]["code"] == overdue[0]["code"]
    assert outbox.notify_overdue(db, ACTOR, "2027-05-08")[0]["code"] != overdue[0]["code"]


def test_retire_template_in_use_refused(db: Database, ready: None) -> None:
    with pytest.raises(ConflictError, match="active rule"):
        notify.retire_template(db, ACTOR, "DEL-DONE")
    notify.retire_rule(db, ACTOR, "R-DEL")
    assert notify.retire_template(db, ACTOR, "DEL-DONE")["status"] == "retired"
