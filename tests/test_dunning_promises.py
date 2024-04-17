"""Dunning policies, runs, promises to pay, broken promises."""

from __future__ import annotations

import pytest

from finance2_seed import ACTOR, overdue_invoice
from linenloop import (
    dunning_policies,
    dunning_runs,
    finance2_reports,
    promises,
    receivables,
)
from linenloop.billing import get_invoice
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.invoice_lifecycle import record_payment

STEPS = "1:reminder:7,8:second_notice:14:250,22:final_notice:7:500"


def make_policy(db: Database, steps: str = STEPS) -> dict:
    return dunning_policies.create_policy(
        db, ACTOR, "STD", "Standard ladder", dunning_policies.parse_steps(steps)
    )


def test_policy_validation() -> None:
    assert dunning_policies.parse_steps(STEPS)[1] == (8, "second_notice", 14, 250)
    with pytest.raises(ValidationError, match="DAYS:ACTION:WAIT"):
        dunning_policies.parse_steps("1:reminder")
    with pytest.raises(ValidationError, match="integers"):
        dunning_policies.parse_steps("soon:reminder:7")


def test_policy_step_rules(db: Database) -> None:
    with pytest.raises(ValidationError, match="strictly increase"):
        make_policy(db, "8:reminder:7,8:second_notice:7")
    with pytest.raises(ValidationError, match="de-escalate"):
        make_policy(db, "1:final_notice:7,8:reminder:7")
    with pytest.raises(ValidationError, match="step action"):
        make_policy(db, "1:shout:7")
    policy = make_policy(db)
    assert [step["action"] for step in policy["steps"]] == [
        "reminder",
        "second_notice",
        "final_notice",
    ]
    assert policy["steps"][2]["fee_cents"] == 500


def test_run_escalates_once_per_step_and_records_legacy(db: Database) -> None:
    overdue_invoice(db, as_of="2027-03-10")  # due 2027-03-03, 7 days over
    make_policy(db)
    preview = dunning_runs.preview_policy(db, "STD", "2027-03-10")
    assert preview["would_create"][0]["step_no"] == 1
    assert preview["balance_cents"] == 1850
    assert dunning_runs.list_items(db) == []  # preview wrote nothing
    run = dunning_runs.run_policy(db, ACTOR, "RUN-1", "STD", "2027-03-10")
    assert run["items_created"] == 1
    assert run["created"][0]["action"] == "reminder"
    assert run["created"][0]["next_action_on"] == "2027-03-17"
    assert [row["level"] for row in receivables.dunning_history(db, "INV-1")] == [1]
    # The fixed ladder now agrees the invoice is at level 1.
    assert receivables.run_dunning(db, ACTOR, "2027-03-10") == []
    repeat = dunning_runs.run_policy(db, ACTOR, "RUN-2", "STD", "2027-03-10")
    assert repeat["items_created"] == 0
    assert repeat["skipped"] == [{"invoice_code": "INV-1", "reason": "already_escalated"}]
    later = dunning_runs.run_policy(db, ACTOR, "RUN-3", "STD", "2027-03-20")
    assert later["created"][0]["step_no"] == 2
    assert later["created"][0]["fee_cents"] == 250
    assert later["fees_cents"] == 250
    summary = finance2_reports.dunning_summary(db, "2027-03-20")
    assert summary["open_balance_cents"] == 3700
    assert summary["fees_cents"] == 250


def test_item_status_lifecycle(db: Database) -> None:
    overdue_invoice(db, as_of="2027-03-10")
    make_policy(db)
    dunning_runs.run_policy(db, ACTOR, "RUN-1", "STD", "2027-03-10")
    item = dunning_runs.list_items(db, run_code="RUN-1")[0]
    with pytest.raises(StateError, match="cannot move"):
        dunning_runs.set_item_status(db, ACTOR, int(item["id"]), "acknowledged", "2027-03-10")
    sent = dunning_runs.set_item_status(db, ACTOR, int(item["id"]), "sent", "2027-03-10")
    assert sent["sent_on"] == "2027-03-10"
    acked = dunning_runs.set_item_status(db, ACTOR, int(item["id"]), "acknowledged", "2027-03-12")
    assert acked["status"] == "acknowledged"


def test_active_promise_suppresses_dunning(db: Database) -> None:
    overdue_invoice(db, as_of="2027-03-10")
    make_policy(db)
    promises.record_promise(
        db, ACTOR, "PR-1", "INV-1", 1850, "2027-03-17", 0, "phone", "accounts payable"
    )
    run = dunning_runs.run_policy(db, ACTOR, "RUN-1", "STD", "2027-03-10")
    assert run["items_created"] == 0
    assert run["skipped"] == [{"invoice_code": "INV-1", "reason": "active_promise"}]


def test_promise_kept_by_balance_reduction(db: Database) -> None:
    overdue_invoice(db, as_of="2027-03-10")
    promise = promises.record_promise(db, ACTOR, "PR-1", "INV-1", 1000, "2027-03-17", 2, "email")
    assert promise["balance_at_promise_cents"] == 1850
    assert promise["remaining_promised_cents"] == 1000
    with pytest.raises(ConflictError, match="already has active promise"):
        promises.record_promise(db, ACTOR, "PR-2", "INV-1", 500, "2027-03-18", 0, "phone")
    record_payment(db, ACTOR, "INV-1", 600, "bank_transfer", "2027-03-12")
    open_result = promises.evaluate_promises(db, ACTOR, "2027-03-15")
    assert len(open_result["still_open"]) == 1
    assert open_result["still_open"][0]["remaining_promised_cents"] == 400
    record_payment(db, ACTOR, "INV-1", 400, "bank_transfer", "2027-03-16")
    result = promises.evaluate_promises(db, ACTOR, "2027-03-16")
    assert [row["code"] for row in result["kept"]] == ["PR-1"]
    assert result["broken"] == []
    assert get_invoice(db, "INV-1")["balance_cents"] == 850


def test_broken_promise_grace_override_and_escalation(db: Database) -> None:
    overdue_invoice(db, as_of="2027-03-10")
    make_policy(db, "1:reminder:7,30:final_notice:7:500")
    dunning_runs.run_policy(db, ACTOR, "RUN-1", "STD", "2027-03-10")
    promises.record_promise(db, ACTOR, "PR-1", "INV-1", 1850, "2027-03-12", 1, "phone")
    # Grace day: 2027-03-13 is not yet broken.
    assert promises.evaluate_promises(db, ACTOR, "2027-03-13")["broken"] == []
    result = promises.evaluate_promises(db, ACTOR, "2027-03-14")
    assert [row["code"] for row in result["broken"]] == ["PR-1"]
    assert result["broken_total_cents"] == 1850
    # A second promise needs a stated override after a broken one.
    with pytest.raises(ConflictError, match="override reason"):
        promises.record_promise(db, ACTOR, "PR-2", "INV-1", 1850, "2027-03-20", 0, "phone")
    # The calendar earns only step 1 at 11 days, but the broken
    # promise forces step 2.
    run = dunning_runs.run_policy(db, ACTOR, "RUN-2", "STD", "2027-03-14")
    assert run["created"][0]["step_no"] == 2
    assert run["created"][0]["action"] == "final_notice"
    summary = promises.promise_summary(db, "2027-03-14")
    assert summary["by_status"]["broken"]["count"] == 1
    assert summary["broken_rate_bps"] == 10000


def test_promise_validation_and_cancel(db: Database) -> None:
    overdue_invoice(db, as_of="2027-03-10")
    with pytest.raises(ConflictError, match="exceeds"):
        promises.record_promise(db, ACTOR, "PR-1", "INV-1", 1851, "2027-03-17", 0, "phone")
    with pytest.raises(ValidationError, match="channel"):
        promises.record_promise(db, ACTOR, "PR-1", "INV-1", 100, "2027-03-17", 0, "pigeon")
    promises.record_promise(db, ACTOR, "PR-1", "INV-1", 100, "2027-03-17", 0, "phone")
    cancelled = promises.cancel_promise(db, ACTOR, "PR-1", "customer disputed the invoice")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError, match="not active"):
        promises.cancel_promise(db, ACTOR, "PR-1", "again")
    listed = promises.list_promises(db, status="cancelled")
    assert [row["code"] for row in listed] == ["PR-1"]
