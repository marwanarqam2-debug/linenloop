"""Config as code: export, plan diff/conflicts, apply, prune."""

from __future__ import annotations

import copy
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import ACTOR, make_item
from linenloop import config_apply, config_as_code, tenancy
from linenloop.config_document import validate_config_document
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.rate_cards import create_card, get_card, set_card_line, set_card_status
from linenloop.tenancy_config import effective_config, set_config_value
from linenloop.tenancy_flags import add_flag, get_flag, set_flag_override


def seed(db: Database) -> dict[str, Any]:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    make_item(db)
    set_config_value(db, ACTOR, "billing.payment_terms_days", "45")
    set_config_value(db, ACTOR, "wash.default_program", "whites_hot", "ACME")
    add_flag(db, ACTOR, "new-flow", "New flow", base_enabled=True, rollout_percent=25)
    set_flag_override(db, ACTOR, "new-flow", "ACME", "on")
    create_card(db, ACTOR, "STD-2027", "Standard 2027")
    set_card_line(db, ACTOR, "STD-2027", "SHT-Q", 1, 185)
    set_card_status(db, ACTOR, "STD-2027", "active")
    return config_as_code.build_config_document(db, "ACME")


def test_export_document_shape(db: Database) -> None:
    document = seed(db)
    assert document["format"] == "linenloop-config"
    assert document["version"] == 1
    assert document["tenant"] == "ACME"
    assert {"key": "billing.payment_terms_days", "scope": "global", "value": "45"} in (
        document["config"]
    )
    assert document["flags"][0]["overrides"] == {"ACME": "on"}
    assert document["rate_cards"][0]["lines"] == [
        {"item": "SHT-Q", "min_quantity": 1, "rental_cents": 185}
    ]
    exported = config_as_code.export_config(db, ACTOR, "ACME")
    assert exported["code"] == "CFG-0001"


def test_plan_of_exported_document_is_all_noop(db: Database) -> None:
    document = seed(db)
    plan = config_as_code.plan_config(db, ACTOR, document)
    assert plan["code"] == "PLAN-0001"
    assert plan["summary"]["conflict"] == 0
    assert plan["summary"]["create"] == 0
    assert plan["summary"]["update"] == 0
    assert plan["summary"]["noop"] >= 5
    applied = config_apply.apply_config(db, ACTOR, plan["code"])
    assert applied["status"] == "applied"
    assert applied["applied_by"] == ACTOR
    with pytest.raises(StateError, match="cannot apply"):
        config_apply.apply_config(db, ACTOR, plan["code"])


def test_plan_and_apply_changes(db: Database) -> None:
    document = seed(db)
    changed = copy.deepcopy(document)
    changed["config"][0]["value"] = "60"
    changed["flags"][0]["rollout_percent"] = 50
    changed["flags"].append(
        {
            "code": "beta",
            "name": "Beta",
            "description": "",
            "base_enabled": False,
            "rollout_percent": 0,
            "status": "active",
            "overrides": {"ACME": "off"},
        }
    )
    changed["rate_cards"].append(
        {
            "code": "PROMO",
            "name": "Promo",
            "status": "active",
            "lines": [{"item": "SHT-Q", "min_quantity": 100, "rental_cents": 150}],
        }
    )
    plan = config_as_code.plan_config(db, ACTOR, changed)
    assert plan["summary"]["update"] == 2
    assert plan["summary"]["create"] == 3  # flag, its override, card
    config_apply.apply_config(db, ACTOR, plan["code"])
    assert effective_config(db, "billing.payment_terms_days")["value"] == 60
    assert get_flag(db, "new-flow")["rollout_percent"] == 50
    assert get_flag(db, "beta")["status"] == "active"
    promo = get_card(db, "PROMO")
    assert promo["status"] == "active"
    assert promo["lines"] == 1


def test_conflicts_are_plan_items_not_exceptions(db: Database) -> None:
    document = seed(db)
    changed = copy.deepcopy(document)
    changed["config"].append({"key": "no.such.key", "scope": "global", "value": "1"})
    changed["config"].append(
        {"key": "security.session_timeout_minutes", "scope": "ACME", "value": "60"}
    )
    changed["rate_cards"][0]["lines"][0]["rental_cents"] = 999  # active card
    changed["flags"][0]["name"] = "Renamed"
    plan = config_as_code.plan_config(db, ACTOR, changed)
    assert plan["summary"]["conflict"] == 4
    reasons = " | ".join(item["reason"] for item in plan["items"] if item["reason"])
    assert "unknown config key" in reasons
    assert "global-only" in reasons
    assert "immutable" in reasons
    assert "identity" in reasons
    with pytest.raises(ConflictError, match="4 conflict"):
        config_apply.apply_config(db, ACTOR, plan["code"])
    assert config_as_code.get_change_set(db, plan["code"])["status"] == "planned"


def test_retired_flag_and_missing_item_conflict(db: Database) -> None:
    document = seed(db)
    from linenloop.tenancy_flags import retire_flag

    retire_flag(db, ACTOR, "new-flow")
    changed = copy.deepcopy(document)
    changed["rate_cards"].append(
        {
            "code": "GHOST",
            "name": "Ghost",
            "status": "draft",
            "lines": [{"item": "NOPE", "min_quantity": 1, "rental_cents": 1}],
        }
    )
    plan = config_as_code.plan_config(db, ACTOR, changed)
    conflicts = [i for i in plan["items"] if i["action"] == "conflict"]
    assert {i["entity_key"] for i in conflicts} == {"new-flow", "GHOST"}


def test_drift_since_plan_marks_conflicted(db: Database) -> None:
    document = seed(db)
    changed = copy.deepcopy(document)
    changed["config"][0]["value"] = "60"
    plan = config_as_code.plan_config(db, ACTOR, changed)
    set_config_value(db, ACTOR, "billing.payment_terms_days", "15")
    with pytest.raises(ConflictError, match="changed since plan"):
        config_apply.apply_config(db, ACTOR, plan["code"])
    assert config_as_code.get_change_set(db, plan["code"])["status"] == "conflicted"
    assert effective_config(db, "billing.payment_terms_days")["value"] == 15


def test_prune_deletes_and_retires(db: Database) -> None:
    document = seed(db)
    pruned = copy.deepcopy(document)
    pruned["prune"] = True
    pruned["config"] = []
    pruned["flags"] = []
    pruned["rate_cards"] = []
    plan = config_as_code.plan_config(db, ACTOR, pruned)
    deletes = [i for i in plan["items"] if i["action"] == "delete"]
    assert len(deletes) == 4  # 2 config, flag, card (override goes with flag entry)
    config_apply.apply_config(db, ACTOR, plan["code"])
    assert effective_config(db, "billing.payment_terms_days")["source"] == "default"
    assert get_flag(db, "new-flow")["status"] == "retired"
    assert get_card(db, "STD-2027")["status"] == "retired"


def test_without_prune_absent_entries_are_kept(db: Database) -> None:
    document = seed(db)
    emptied = {**document, "config": [], "flags": [], "rate_cards": []}
    plan = config_as_code.plan_config(db, ACTOR, emptied)
    assert plan["items"] == []
    config_apply.apply_config(db, ACTOR, plan["code"])
    assert effective_config(db, "billing.payment_terms_days")["value"] == 45


def test_draft_card_lines_update_and_status(db: Database) -> None:
    make_item(db)
    create_card(db, ACTOR, "DRAFT-1", "Draft")
    set_card_line(db, ACTOR, "DRAFT-1", "SHT-Q", 1, 200)
    document = config_as_code.build_config_document(db)
    changed = copy.deepcopy(document)
    changed["rate_cards"][0]["lines"] = [{"item": "SHT-Q", "min_quantity": 50, "rental_cents": 170}]
    changed["rate_cards"][0]["status"] = "active"
    plan = config_as_code.plan_config(db, ACTOR, changed)
    assert plan["summary"]["update"] == 1
    config_apply.apply_config(db, ACTOR, plan["code"])
    card = get_card(db, "DRAFT-1")
    assert (card["status"], card["lines"]) == ("active", 1)


@pytest.mark.parametrize(
    "document, message",
    [
        ({"format": "other", "version": 1}, "format must be"),
        ({"format": "linenloop-config", "version": 2}, "version must be 1"),
        ({"format": "linenloop-config", "version": 1, "surprise": []}, "unknown key"),
        ({"format": "linenloop-config", "version": 1, "prune": "yes"}, "true or false"),
        (
            {
                "format": "linenloop-config",
                "version": 1,
                "flags": [
                    {
                        "code": "x",
                        "name": "X",
                        "base_enabled": 1,
                        "rollout_percent": 0,
                        "status": "active",
                    }
                ],
            },
            "true or false",
        ),
        (
            {
                "format": "linenloop-config",
                "version": 1,
                "rate_cards": [
                    {
                        "code": "C",
                        "name": "C",
                        "status": "draft",
                        "lines": [{"item": "SHT-Q", "min_quantity": 1, "rental_cents": 1.85}],
                    }
                ],
            },
            "integer cents",
        ),
    ],
)
def test_document_structural_refusals(document: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        validate_config_document(document)


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_plan_from_file_and_export_file(db: Database, tmp_path: Path) -> None:
    seed(db)
    written = config_apply.write_config_export_file(db, ACTOR, "config.json", tmp_path, "ACME")
    assert written["code"] == "CFG-0001"
    assert (tmp_path / "config.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValidationError, match="already exists"):
        config_apply.write_config_export_file(db, ACTOR, "config.json", tmp_path, "ACME")
    plan = config_as_code.plan_config_file(db, ACTOR, "config.json", str(tmp_path))
    assert plan["summary"]["conflict"] == 0
    with pytest.raises(ValidationError, match="escapes its base"):
        config_as_code.plan_config_file(db, ACTOR, "../config.json", str(tmp_path))


def test_document_duplicate_identities_refused() -> None:
    base = {
        "format": "linenloop-config",
        "version": 1,
        "tenant": None,
        "prune": False,
        "config": [],
        "flags": [],
        "rate_cards": [],
    }
    entry = {"key": "billing.tax_rate_bps", "scope": "global", "value": "0"}
    with pytest.raises(ValidationError, match="twice"):
        validate_config_document({**base, "config": [entry, entry]})
    flag = {
        "code": "x",
        "name": "X",
        "description": "",
        "base_enabled": False,
        "rollout_percent": 0,
        "status": "active",
        "overrides": {},
    }
    with pytest.raises(ValidationError, match="twice"):
        validate_config_document({**base, "flags": [flag, flag]})
    with pytest.raises(ValidationError, match="override state"):
        validate_config_document({**base, "flags": [{**flag, "overrides": {"ACME": "maybe"}}]})
    card = {
        "code": "C",
        "name": "C",
        "status": "draft",
        "lines": [
            {"item": "SHT-Q", "min_quantity": 1, "rental_cents": 1},
            {"item": "SHT-Q", "min_quantity": 1, "rental_cents": 2},
        ],
    }
    with pytest.raises(ValidationError, match="twice"):
        validate_config_document({**base, "rate_cards": [card]})
