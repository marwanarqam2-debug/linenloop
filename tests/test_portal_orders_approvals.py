"""Portal orders, suggestions, approval chains, delegation, escalation."""

from __future__ import annotations

import pytest

from linenloop import (
    portal_approvals,
    portal_delegations,
    portal_orders,
    portal_rules,
    portal_suggest,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from portal_seed import ACTOR, account, portal_world

PLACED = "2027-02-01T10:00"  # Monday, inside the window, before cut-off
DELIVERY = "2027-02-03"  # Wednesday, lead 2 days, a delivery weekday


def big_order(db: Database, code: str = "PO-1") -> dict[str, object]:
    return portal_orders.create_order(
        db, ACTOR, code, "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 50, "TWL-B": 100}
    )


def test_suggestion_par_counts_and_adjustments(db: Database) -> None:
    portal_world(db)
    portal_suggest.record_stock_count(db, ACTOR, "CNT-1", "ORD-1", "C-1", "SHT-Q", 63, "2027-01-30")
    portal_suggest.record_stock_count(
        db, ACTOR, "CNT-2", "ORD-1", "C-1", "TWL-B", 198, "2027-01-30"
    )
    portal_rules.set_rule_line(db, ACTOR, "RULE-1", "TWL-B", 20, 300, pack_multiple=5)
    result = portal_suggest.suggest_order(db, "ORD-1", "C-1", PLACED)
    lines = {row["item_code"]: row for row in result["lines"]}  # type: ignore[attr-defined]
    # Sheets: par 100 - 63 = 37, rounded up to pack 5 = 40.
    assert lines["SHT-Q"]["shortfall"] == 37
    assert lines["SHT-Q"]["suggested_qty"] == 40
    assert lines["SHT-Q"]["amount_cents"] == 40 * 150
    assert lines["SHT-Q"]["counted"] is True
    # Towels: par 200 - 198 = 2, pack 5, lifted to rule-line minimum 20.
    assert lines["TWL-B"]["suggested_qty"] == 20
    assert lines["TWL-B"]["adjustments"] == "lifted_to_minimum"
    assert result["total_pieces"] == 60
    assert result["total_cents"] == 6000 + 1200
    assert result["within_total_bounds"] is True
    assert result["rule_code"] == "RULE-1"


def test_suggestion_uncounted_is_full_par_and_flagged(db: Database) -> None:
    portal_world(db)
    result = portal_suggest.suggest_order(db, "ORD-1", "C-1", PLACED)
    lines = {row["item_code"]: row for row in result["lines"]}  # type: ignore[attr-defined]
    assert lines["SHT-Q"]["counted"] is False
    assert lines["SHT-Q"]["on_hand"] is None
    assert lines["SHT-Q"]["suggested_qty"] == 100
    assert lines["TWL-B"]["suggested_qty"] == 200
    assert result["total_pieces"] == 300
    assert result["total_cents"] == 100 * 150 + 200 * 60


def test_order_creation_exact_totals_and_snapshots(db: Database) -> None:
    portal_world(db)
    portal_suggest.record_stock_count(db, ACTOR, "CNT-1", "ORD-1", "C-1", "SHT-Q", 63, "2027-01-30")
    order = big_order(db)
    assert order["status"] == "draft"
    assert order["total_pieces"] == 150
    assert order["total_cents"] == 50 * 150 + 100 * 60
    assert order["rule_code"] == "RULE-1"
    lines = {row["item_code"]: row for row in order["lines"]}  # type: ignore[attr-defined]
    assert lines["SHT-Q"]["unit_cents"] == 150
    assert lines["SHT-Q"]["amount_cents"] == 7500
    assert lines["SHT-Q"]["par_level"] == 100
    assert lines["SHT-Q"]["on_hand"] == 63
    assert lines["SHT-Q"]["suggested_qty"] == 40
    assert lines["TWL-B"]["on_hand"] is None
    assert order["approval_steps"] == []


def test_order_placement_window_cutoff_and_lead(db: Database) -> None:
    portal_world(db)
    # Sunday placement is not an order day.
    with pytest.raises(ValidationError, match="not an order day"):
        portal_orders.create_order(
            db,
            ACTOR,
            "PO-X",
            "ORD-1",
            "C-1",
            "2027-02-07T10:00",
            "2027-02-10",
            {"SHT-Q": 10},
        )
    # Before the window opens.
    with pytest.raises(ValidationError, match="outside the order window"):
        portal_orders.create_order(
            db,
            ACTOR,
            "PO-X",
            "ORD-1",
            "C-1",
            "2027-02-01T05:30",
            DELIVERY,
            {"SHT-Q": 10},
        )
    # After cut-off 14:00 counts from Tuesday, so Wednesday is too soon.
    with pytest.raises(ValidationError, match="earliest date 2027-02-04"):
        portal_orders.create_order(
            db,
            ACTOR,
            "PO-X",
            "ORD-1",
            "C-1",
            "2027-02-01T15:00",
            DELIVERY,
            {"SHT-Q": 10},
        )
    # Thursday is not a contract delivery weekday.
    with pytest.raises(ValidationError, match="not a delivery day"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, "2027-02-04", {"SHT-Q": 10}
        )
    # Exactly at cut-off still counts from Monday.
    order = portal_orders.create_order(
        db, ACTOR, "PO-OK", "ORD-1", "C-1", "2027-02-01T14:00", DELIVERY, {"SHT-Q": 10}
    )
    assert order["code"] == "PO-OK"


def test_order_line_bounds_pack_and_scope(db: Database) -> None:
    portal_world(db)
    with pytest.raises(ValidationError, match="outside 5-300"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 305}
        )
    with pytest.raises(ValidationError, match="not a multiple of pack 5"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 12}
        )
    with pytest.raises(ValidationError, match="total 5 pieces is outside 10-500"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 5}
        )
    with pytest.raises(ValidationError, match="not on contract"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-1", "C-1", PLACED, DELIVERY, {"NAP-1": 10}
        )
    with pytest.raises(StateError, match=r"viewer.*placing orders needs orderer"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "VIEW-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 10}
        )
    # ORD-2 is homed at south; C-1 serves north.
    with pytest.raises(StateError, match="has no access"):
        portal_orders.create_order(
            db, ACTOR, "PO-X", "ORD-2", "C-1", PLACED, DELIVERY, {"SHT-Q": 10}
        )
    with pytest.raises(ValidationError, match="whole pieces"):
        portal_orders.create_order(
            db,
            ACTOR,
            "PO-X",
            "ORD-1",
            "C-1",
            PLACED,
            DELIVERY,
            {"SHT-Q": True},  # type: ignore[dict-item]
        )


def test_submit_auto_approve_under_threshold(db: Database) -> None:
    portal_world(db)
    portal_orders.create_order(db, ACTOR, "PO-S", "ORD-1", "C-1", PLACED, DELIVERY, {"SHT-Q": 10})
    submitted = portal_approvals.submit_order(db, ACTOR, "PO-S", "2027-02-01")
    assert submitted["status"] == "approved"
    assert submitted["auto_approved"] == 1
    assert submitted["approval_steps"] == []
    with pytest.raises(StateError, match="not draft"):
        portal_approvals.submit_order(db, ACTOR, "PO-S", "2027-02-01")


def test_approval_chain_two_levels_and_segregation(db: Database) -> None:
    portal_world(db)
    big_order(db)
    submitted = portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    assert submitted["status"] == "pending_approval"
    steps = submitted["approval_steps"]
    assert [(s["level"], s["required_role"], s["status"], s["due_on"]) for s in steps] == [  # type: ignore[attr-defined]
        (1, "approver", "pending", "2027-02-03"),
        (2, "admin", "pending", "2027-02-03"),
    ]
    with pytest.raises(StateError, match="segregation forbids"):
        portal_approvals.decide_order(db, ACTOR, "PO-1", "ORD-1", "approved", "2027-02-01")
    # Admin deciding level 1 is allowed (role at least approver)...
    decided = portal_approvals.decide_order(db, ACTOR, "PO-1", "ADM-1", "approved", "2027-02-01")
    assert decided["status"] == "pending_approval"
    # ...but the approver cannot decide the admin level.
    with pytest.raises(StateError, match="level 2 needs admin"):
        portal_approvals.decide_order(db, ACTOR, "PO-1", "APP-1", "approved", "2027-02-02")
    final = portal_approvals.decide_order(
        db, ACTOR, "PO-1", "ADM-1", "approved", "2027-02-02", note="ok"
    )
    assert final["status"] == "approved"
    assert final["decided_on"] == "2027-02-02"
    assert [s["decided_by"] for s in final["approval_steps"]] == ["ADM-1", "ADM-1"]  # type: ignore[attr-defined]


def test_rejection_skips_remaining_steps(db: Database) -> None:
    portal_world(db)
    big_order(db)
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    rejected = portal_approvals.decide_order(
        db, ACTOR, "PO-1", "APP-1", "rejected", "2027-02-01", note="too much"
    )
    assert rejected["status"] == "rejected"
    assert [s["status"] for s in rejected["approval_steps"]] == ["rejected", "skipped"]  # type: ignore[attr-defined]
    with pytest.raises(StateError, match="not pending approval"):
        portal_approvals.decide_order(db, ACTOR, "PO-1", "ADM-1", "approved", "2027-02-02")


def test_delegation_lets_orderer_decide_within_cap(db: Database) -> None:
    portal_world(db)
    account(db, "ORD-3", "orderer")
    portal_delegations.add_delegation(
        db,
        ACTOR,
        "DEL-1",
        "APP-1",
        "ORD-3",
        "2027-02-01",
        "2027-02-28",
        20000,
        "approver on leave",
    )
    big_order(db)
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    decided = portal_approvals.decide_order(db, ACTOR, "PO-1", "ORD-3", "approved", "2027-02-02")
    step = decided["approval_steps"][0]  # type: ignore[index]
    assert step["decided_by"] == "ORD-3"
    assert step["delegated_from"] == "APP-1"
    # The delegation does not stretch to the admin level.
    with pytest.raises(StateError, match="level 2 needs admin"):
        portal_approvals.decide_order(db, ACTOR, "PO-1", "ORD-3", "approved", "2027-02-02")
    with pytest.raises(ConflictError, match="already covers this pair"):
        portal_delegations.add_delegation(
            db,
            ACTOR,
            "DEL-2",
            "APP-1",
            "ORD-3",
            "2027-02-15",
            "2027-03-15",
            5000,
            "overlap",
        )
    portal_delegations.revoke_delegation(db, ACTOR, "DEL-1", "2027-02-03")
    with pytest.raises(StateError, match="is revoked"):
        portal_delegations.revoke_delegation(db, ACTOR, "DEL-1", "2027-02-03")


def test_delegation_cap_and_window_refuse(db: Database) -> None:
    portal_world(db)
    account(db, "ORD-3", "orderer")
    portal_delegations.add_delegation(
        db,
        ACTOR,
        "DEL-1",
        "APP-1",
        "ORD-3",
        "2027-02-01",
        "2027-02-28",
        10000,
        "small orders only",
    )
    big_order(db)  # 13500 cents, above the 10000 cap
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    with pytest.raises(StateError, match="live delegation covering it"):
        portal_approvals.decide_order(db, ACTOR, "PO-1", "ORD-3", "approved", "2027-02-02")
    with pytest.raises(ValidationError, match="delegate to itself"):
        portal_delegations.add_delegation(
            db, ACTOR, "DEL-2", "APP-1", "APP-1", "2027-03-01", "2027-03-31", 1, "x"
        )


def test_escalation_raises_overdue_steps_once(db: Database) -> None:
    portal_world(db)
    big_order(db)
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    pending = portal_approvals.pending_approvals(db, "HTL-01", "2027-02-04")
    assert len(pending) == 2
    assert all(row["overdue"] for row in pending)
    result = portal_approvals.escalate_overdue(db, ACTOR, "2027-02-04")
    assert result["count"] == 2
    assert result["escalated"] == [
        {"order_code": "PO-1", "level": 1, "from_role": "approver", "to_role": "admin"},
        {"order_code": "PO-1", "level": 2, "from_role": "admin", "to_role": "admin"},
    ]
    # Escalated steps are not escalated again, and stay decidable.
    assert portal_approvals.escalate_overdue(db, ACTOR, "2027-02-05")["count"] == 0
    decided = portal_approvals.decide_order(db, ACTOR, "PO-1", "ADM-1", "approved", "2027-02-05")
    assert decided["approval_steps"][0]["status"] == "approved"  # type: ignore[index]
    assert decided["approval_steps"][0]["escalated_on"] == "2027-02-04"  # type: ignore[index]


def test_cancel_rules_and_close_guard(db: Database) -> None:
    portal_world(db)
    big_order(db)
    portal_approvals.submit_order(db, ACTOR, "PO-1", "2027-02-01")
    with pytest.raises(StateError, match="only the requester or an admin"):
        portal_orders.cancel_order(db, ACTOR, "PO-1", "APP-1", "no", "2027-02-01")
    from linenloop import portal_accounts

    with pytest.raises(ConflictError, match="awaiting approval"):
        portal_accounts.set_account_status(db, ACTOR, "ORD-1", "closed")
    cancelled = portal_orders.cancel_order(db, ACTOR, "PO-1", "ORD-1", "changed mind", "2027-02-01")
    assert cancelled["status"] == "cancelled"
    assert [s["status"] for s in cancelled["approval_steps"]] == ["skipped", "skipped"]  # type: ignore[attr-defined]
    with pytest.raises(StateError, match="is already cancelled"):
        portal_orders.cancel_order(db, ACTOR, "PO-1", "ORD-1", "again", "2027-02-02")


def test_policy_overlap_and_threshold_either_trips(db: Database) -> None:
    portal_world(db)
    with pytest.raises(ConflictError, match="POL-1 already covers this scope"):
        portal_delegations.add_policy(db, ACTOR, "POL-2", "HTL-01", 1, 1, "approver", "2027-06-01")
    # Pieces alone trip the chain: 105 towels = 6300 cents, 105 pieces.
    portal_orders.create_order(db, ACTOR, "PO-P", "ORD-1", "C-1", PLACED, DELIVERY, {"TWL-B": 105})
    submitted = portal_approvals.submit_order(db, ACTOR, "PO-P", "2027-02-01")
    assert submitted["status"] == "pending_approval"
    assert submitted["total_cents"] == 6300
