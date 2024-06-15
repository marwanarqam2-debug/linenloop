"""Chef wear exchange and hygiene audit scoring/state machines."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from foodbev_seed import make_audit, make_chef, make_programme, seed_restaurant
from linenloop import fb_chef, fb_hygiene, fb_hygiene_actions
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_chef_exchange_missing_sets_priced(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    chef = make_chef(db)
    assert chef["next_exchange_due_on"] == "2027-01-11"  # starts + 7 days
    result = fb_chef.record_exchange(db, ACTOR, "CHEF-1", "2027-01-11", 4, 5)
    assert result["exchange"]["missing_sets"] == 1
    assert result["exchange"]["missing_charge_cents"] == 8000  # JKT-1 replacement
    assert result["next_exchange_due_on"] == "2027-01-18"


def test_chef_exchange_guards(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_chef(db)
    with pytest.raises(ConflictError, match="unrecorded stock"):
        fb_chef.record_exchange(db, ACTOR, "CHEF-1", "2027-01-11", 5, 6)
    with pytest.raises(ValidationError, match="moves nothing"):
        fb_chef.record_exchange(db, ACTOR, "CHEF-1", "2027-01-11", 0, 0)
    with pytest.raises(ConflictError, match="already has assignment"):
        fb_chef.add_assignment(
            db,
            ACTOR,
            "CHEF-2",
            "RST-01",
            "main",
            "W-ANA",
            "JKT-1",
            "head_chef",
            "L",
            5,
            7,
            "2027-01-04",
        )


def test_chef_size_change_and_overdue(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_chef(db)
    with pytest.raises(ConflictError, match="already size"):
        fb_chef.change_size(db, ACTOR, "CHEF-1", "M", "same")
    changed = fb_chef.change_size(db, ACTOR, "CHEF-1", "L", "refit")
    assert changed["size_label"] == "L"
    assert fb_chef.overdue_exchanges(db, "2027-01-11") == []
    overdue = fb_chef.overdue_exchanges(db, "2027-01-15")
    assert [r["code"] for r in overdue] == ["CHEF-1"]
    assert overdue[0]["days_overdue"] == 4
    fb_chef.set_assignment_status(db, ACTOR, "CHEF-1", "paused")
    assert fb_chef.overdue_exchanges(db, "2027-01-15") == []


def _score_all(db: Database, storage: int, handling: int) -> None:
    audit = fb_hygiene.get_audit(db, "HYG-1")
    items = {i["label"]: i["id"] for i in audit["items"]}
    fb_hygiene.score_item(
        db,
        ACTOR,
        "HYG-1",
        items["Clean linen separated"],
        storage,
        "" if storage == 40 else "mixed shelving seen",
    )
    fb_hygiene.score_item(
        db,
        ACTOR,
        "HYG-1",
        items["Soiled bags sealed"],
        handling,
        "" if handling == 60 else "two bags open",
    )


def test_hygiene_pass_conditional_fail(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)
    fb_hygiene.start_audit(db, ACTOR, "HYG-1", "2027-02-01")
    _score_all(db, 40, 45)  # 85/100 = 8500 bps >= 8000 threshold
    done = fb_hygiene.complete_audit(db, ACTOR, "HYG-1", "2027-02-01")
    assert done["outcome"] == "pass"
    assert done["score_bps"] == 8500
    with pytest.raises(StateError, match="only conditional or failed"):
        fb_hygiene_actions.schedule_reaudit(db, ACTOR, "HYG-1", "HYG-2", 14, "Ivy")


def test_hygiene_critical_failure_overrides_score(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db, threshold_bps=5000)
    fb_hygiene.start_audit(db, ACTOR, "HYG-1", "2027-02-01")
    _score_all(db, 0, 60)  # 60% arithmetically, but critical item zero
    done = fb_hygiene.complete_audit(db, ACTOR, "HYG-1", "2027-02-01")
    assert done["score_bps"] == 6000
    assert done["critical_failed"] is True
    assert done["outcome"] == "fail"


def test_hygiene_conditional_and_reaudit_copies_checklist(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)  # threshold 8000
    fb_hygiene.start_audit(db, ACTOR, "HYG-1", "2027-02-01")
    _score_all(db, 40, 35)  # 75/100 = 7500, within 1000 of threshold
    done = fb_hygiene.complete_audit(db, ACTOR, "HYG-1", "2027-02-02")
    assert done["outcome"] == "conditional"
    reaudit = fb_hygiene_actions.schedule_reaudit(db, ACTOR, "HYG-1", "HYG-2", 14, "Ivy")
    assert reaudit["scheduled_on"] == "2027-02-16"
    assert reaudit["parent_audit_id"] == done["id"]
    assert [i["label"] for i in reaudit["items"]] == [
        "Clean linen separated",
        "Soiled bags sealed",
    ]
    assert all(i["score_points"] is None for i in reaudit["items"])
    with pytest.raises(ConflictError, match="already has re-audit"):
        fb_hygiene_actions.schedule_reaudit(db, ACTOR, "HYG-1", "HYG-3", 14, "Ivy")


def test_hygiene_scoring_guards(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    audit = make_audit(db)
    item_id = audit["items"][0]["id"]
    with pytest.raises(StateError, match="start it"):
        fb_hygiene.score_item(db, ACTOR, "HYG-1", item_id, 40)
    fb_hygiene.start_audit(db, ACTOR, "HYG-1", "2027-02-01")
    with pytest.raises(ValidationError, match="exceeds the item maximum"):
        fb_hygiene.score_item(db, ACTOR, "HYG-1", item_id, 41, "great")
    with pytest.raises(ValidationError, match="evidence is required"):
        fb_hygiene.score_item(db, ACTOR, "HYG-1", item_id, 30)
    with pytest.raises(ConflictError, match="unscored"):
        fb_hygiene.complete_audit(db, ACTOR, "HYG-1", "2027-02-01")
    with pytest.raises(StateError, match="checklist is frozen"):
        fb_hygiene.add_audit_item(db, ACTOR, "HYG-1", "records", "Logs kept", 10)


def test_corrective_actions_lifecycle_and_overdue(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)
    audit = fb_hygiene_actions.add_action(
        db, ACTOR, "HYG-1", "Separate clean store", "Ana", "2027-02-10", "critical"
    )
    action_id = audit["actions"][0]["id"]
    overdue = fb_hygiene_actions.overdue_actions(db, "2027-02-15")
    assert [r["id"] for r in overdue] == [action_id]
    assert overdue[0]["days_overdue"] == 5
    with pytest.raises(StateError):  # open -> verified skips done
        fb_hygiene_actions.set_action_status(
            db, ACTOR, "HYG-1", action_id, "verified", "2027-02-15"
        )
    fb_hygiene_actions.set_action_status(db, ACTOR, "HYG-1", action_id, "done", "2027-02-15")
    done = fb_hygiene_actions.set_action_status(
        db, ACTOR, "HYG-1", action_id, "verified", "2027-02-16"
    )
    assert done["actions"][0]["status"] == "verified"
    assert done["actions"][0]["closed_on"] == "2027-02-16"
    assert fb_hygiene_actions.overdue_actions(db, "2027-02-20") == []


def test_chef_wearer_from_other_site_refused(db: Database) -> None:
    from linenloop.uniforms import add_wearer

    seed_restaurant(db)
    make_programme(db)
    add_wearer(db, ACTOR, "W-BOB", "RST-02", "Bob", site_code="north")
    with pytest.raises(StateError, match="belongs to customer"):
        fb_chef.add_assignment(
            db,
            ACTOR,
            "CHEF-X",
            "RST-01",
            "main",
            "W-BOB",
            "JKT-1",
            "commis",
            "M",
            3,
            7,
            "2027-01-04",
        )
    add_wearer(db, ACTOR, "W-ANA", "RST-01", "Ana", site_code="main")
    with pytest.raises(ValidationError, match="uniform"):
        fb_chef.add_assignment(
            db,
            ACTOR,
            "CHEF-Y",
            "RST-01",
            "main",
            "W-ANA",
            "NAP-1",
            "commis",
            "M",
            3,
            7,
            "2027-01-04",
        )


def test_chef_ended_assignment_is_terminal(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_chef(db)
    fb_chef.set_assignment_status(db, ACTOR, "CHEF-1", "ended")
    with pytest.raises(StateError, match="has ended"):
        fb_chef.change_size(db, ACTOR, "CHEF-1", "L", "refit")
    with pytest.raises(StateError, match="not active"):
        fb_chef.record_exchange(db, ACTOR, "CHEF-1", "2027-01-11", 5, 5)
    # A fresh assignment for the same wearer/item is allowed after ending.
    again = fb_chef.add_assignment(
        db,
        ACTOR,
        "CHEF-2",
        "RST-01",
        "main",
        "W-ANA",
        "JKT-1",
        "head_chef",
        "L",
        5,
        7,
        "2027-02-01",
    )
    assert again["size_label"] == "L"


def test_hygiene_cancel_and_duplicate_item(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)
    with pytest.raises(ConflictError, match="already checks"):
        fb_hygiene.add_audit_item(db, ACTOR, "HYG-1", "storage", "Clean linen separated", 10)
    cancelled = fb_hygiene.cancel_audit(db, ACTOR, "HYG-1", "site closed for refit")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        fb_hygiene.start_audit(db, ACTOR, "HYG-1", "2027-02-02")
    with pytest.raises(StateError, match="cancelled"):
        fb_hygiene_actions.add_action(db, ACTOR, "HYG-1", "Fix it", "Ana", "2027-02-10", "minor")


def test_action_reopen_from_done(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)
    audit = fb_hygiene_actions.add_action(
        db, ACTOR, "HYG-1", "Seal bags", "Ana", "2027-02-10", "major"
    )
    action_id = audit["actions"][0]["id"]
    fb_hygiene_actions.set_action_status(db, ACTOR, "HYG-1", action_id, "done", "2027-02-09")
    reopened = fb_hygiene_actions.set_action_status(
        db, ACTOR, "HYG-1", action_id, "open", "2027-02-10"
    )
    assert reopened["actions"][0]["status"] == "open"
    assert reopened["open_actions"] == 1
    with pytest.raises(ValidationError, match="before the audit was scheduled"):
        fb_hygiene_actions.add_action(db, ACTOR, "HYG-1", "Too early", "Ana", "2027-01-01", "minor")


def test_hygiene_fail_below_conditional_band(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_audit(db)  # threshold 8000, conditional floor 7000
    fb_hygiene.start_audit(db, ACTOR, "HYG-1", "2027-02-01")
    _score_all(db, 40, 25)  # 65/100 = 6500 bps
    done = fb_hygiene.complete_audit(db, ACTOR, "HYG-1", "2027-02-01")
    assert done["outcome"] == "fail"
    assert done["critical_failed"] is False
