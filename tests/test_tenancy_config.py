"""Typed configuration, resolution, history and feature flags."""

from __future__ import annotations

import itertools
import random

import pytest

from conftest import ACTOR
from linenloop import (
    tenancy,
    tenancy_config,
    tenancy_config_reports,
    tenancy_flag_reports,
    tenancy_flags,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.tenancy_config_keys import CONFIG_KEYS, get_config_key, parse_config_value


def seed_tenants(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    tenancy.add_tenant(db, ACTOR, "BETA", "Beta")


def test_declared_keys_have_parseable_defaults() -> None:
    assert len(CONFIG_KEYS) == 12
    for spec in CONFIG_KEYS.values():
        # Every default must survive its own validator in operator
        # spelling; money defaults are stored as cents, entered decimal.
        spelling = "0.00" if spec.value_type == "money_cents" else spec.default
        assert parse_config_value(spec, spelling) == spec.default


def test_list_config_keys_scope_filter() -> None:
    tenant_keys = {row["key"] for row in tenancy_config.list_config_keys("tenant")}
    assert "tenancy.isolation_strict" in tenant_keys
    assert "security.session_timeout_minutes" not in tenant_keys
    global_keys = {row["key"] for row in tenancy_config.list_config_keys("global")}
    assert "security.session_timeout_minutes" in global_keys
    assert "tenancy.isolation_strict" not in global_keys
    with pytest.raises(ValidationError):
        tenancy_config.list_config_keys("universe")


def test_unknown_key_refused(db: Database) -> None:
    with pytest.raises(ValidationError, match="unknown config key"):
        tenancy_config.set_config_value(db, ACTOR, "billing.nope", "1")
    with pytest.raises(ValidationError, match="unknown config key"):
        tenancy_config.effective_config(db, "nope")


def test_default_resolution(db: Database) -> None:
    seed_tenants(db)
    result = tenancy_config.effective_config(db, "billing.payment_terms_days", "ACME")
    assert result["value"] == 30
    assert result["source"] == "default"
    assert result["updated_by"] == ""


def test_global_then_tenant_resolution(db: Database) -> None:
    seed_tenants(db)
    tenancy_config.set_config_value(db, ACTOR, "billing.payment_terms_days", "45")
    acme = tenancy_config.effective_config(db, "billing.payment_terms_days", "ACME")
    assert (acme["value"], acme["source"]) == (45, "global")
    tenancy_config.set_config_value(
        db, ACTOR, "billing.payment_terms_days", "14", tenant_code="ACME"
    )
    acme = tenancy_config.effective_config(db, "billing.payment_terms_days", "ACME")
    assert (acme["value"], acme["source"], acme["updated_by"]) == (14, "tenant", ACTOR)
    beta = tenancy_config.effective_config(db, "billing.payment_terms_days", "BETA")
    assert (beta["value"], beta["source"]) == (45, "global")


def test_unset_falls_through_layers(db: Database) -> None:
    seed_tenants(db)
    tenancy_config.set_config_value(db, ACTOR, "billing.payment_terms_days", "45")
    tenancy_config.set_config_value(
        db, ACTOR, "billing.payment_terms_days", "14", tenant_code="ACME"
    )
    result = tenancy_config.unset_config_value(
        db, ACTOR, "billing.payment_terms_days", tenant_code="ACME"
    )
    assert (result["value"], result["source"]) == (45, "global")
    result = tenancy_config.unset_config_value(db, ACTOR, "billing.payment_terms_days")
    assert (result["value"], result["source"]) == (30, "default")
    with pytest.raises(NotFoundError, match="is not set"):
        tenancy_config.unset_config_value(db, ACTOR, "billing.payment_terms_days")


def test_typed_parsing_and_validation(db: Database) -> None:
    seed_tenants(db)
    result = tenancy_config.set_config_value(
        db, ACTOR, "deliveries.require_signature", "YES", tenant_code="ACME"
    )
    assert result["value"] is True
    assert result["value_text"] == "true"
    with pytest.raises(ValidationError, match="true or false"):
        tenancy_config.set_config_value(db, ACTOR, "deliveries.require_signature", "maybe")
    with pytest.raises(ValidationError, match="at most 365"):
        tenancy_config.set_config_value(db, ACTOR, "billing.payment_terms_days", "366")
    with pytest.raises(ValidationError, match="whole number"):
        tenancy_config.set_config_value(db, ACTOR, "billing.payment_terms_days", "30.5")
    with pytest.raises(ValidationError, match="must be one of"):
        tenancy_config.set_config_value(db, ACTOR, "wash.default_program", "boil")
    choice = tenancy_config.set_config_value(db, ACTOR, "wash.default_program", "Delicates")
    assert choice["value"] == "delicates"


def test_money_and_percent_values(db: Database) -> None:
    result = tenancy_config.set_config_value(db, ACTOR, "billing.minimum_charge", "12.50")
    assert result["value"] == 1250
    assert result["value_text"] == "1250"
    assert result["display"] == "12.50"
    with pytest.raises(ValidationError, match="fractional cents"):
        tenancy_config.set_config_value(db, ACTOR, "billing.minimum_charge", "1.234")
    tax = tenancy_config.set_config_value(db, ACTOR, "billing.tax_rate_bps", "1400")
    assert tax["value"] == 1400
    assert tax["display"] == "14.00%"
    with pytest.raises(ValidationError, match="at most 10000"):
        tenancy_config.set_config_value(db, ACTOR, "billing.tax_rate_bps", "10001")


def test_scope_rules(db: Database) -> None:
    seed_tenants(db)
    with pytest.raises(StateError, match="global-only"):
        tenancy_config.set_config_value(
            db, ACTOR, "security.session_timeout_minutes", "60", tenant_code="ACME"
        )
    with pytest.raises(StateError, match="tenant-scoped"):
        tenancy_config.set_config_value(db, ACTOR, "tenancy.isolation_strict", "true")
    result = tenancy_config.set_config_value(
        db, ACTOR, "tenancy.isolation_strict", "true", tenant_code="ACME"
    )
    assert result["value"] is True
    # The other tenant still resolves the declared default.
    beta = tenancy_config.effective_config(db, "tenancy.isolation_strict", "BETA")
    assert (beta["value"], beta["source"]) == (False, "default")


def test_set_for_suspended_tenant_refused(db: Database) -> None:
    seed_tenants(db)
    tenancy.set_tenant_status(db, ACTOR, "ACME", "suspended")
    with pytest.raises(StateError, match="only active tenants"):
        tenancy_config.set_config_value(
            db, ACTOR, "billing.payment_terms_days", "14", tenant_code="ACME"
        )
    # Reads still answer for a suspended tenant.
    assert tenancy_config.effective_config(db, "billing.payment_terms_days", "ACME")["value"] == 30


def test_config_history_records_set_and_unset(db: Database) -> None:
    seed_tenants(db)
    tenancy_config.set_config_value(
        db, ACTOR, "billing.payment_terms_days", "45", reason="policy change"
    )
    tenancy_config.set_config_value(db, "pat", "billing.payment_terms_days", "60")
    tenancy_config.unset_config_value(db, ACTOR, "billing.payment_terms_days")
    history = tenancy_config_reports.config_history(db, key="billing.payment_terms_days")
    assert [(h["action"], h["old_value"], h["new_value"], h["actor"]) for h in history] == [
        ("unset", "60", None, ACTOR),
        ("set", "45", "60", "pat"),
        ("set", None, "45", ACTOR),
    ]
    assert history[2]["reason"] == "policy change"
    assert history[0]["tenant_code"] == ""


def test_config_diff_and_snapshot(db: Database) -> None:
    seed_tenants(db)
    assert tenancy_config_reports.config_diff(db, "ACME") == []
    tenancy_config.set_config_value(db, ACTOR, "billing.payment_terms_days", "45")
    tenancy_config.set_config_value(
        db, ACTOR, "billing.payment_terms_days", "14", tenant_code="ACME"
    )
    tenancy_config.set_config_value(db, ACTOR, "wash.default_program", "heavy", tenant_code="ACME")
    diff = tenancy_config_reports.config_diff(db, "ACME")
    assert [(d["key"], d["tenant_value"], d["global_value"]) for d in diff] == [
        ("billing.payment_terms_days", "14", "45"),
        ("wash.default_program", "heavy", "standard"),
    ]
    snapshot = tenancy_config_reports.config_snapshot(db, "ACME")
    assert '"billing.payment_terms_days": 14' in snapshot
    assert '"wash.default_program": "heavy"' in snapshot


def test_effective_all_and_stored_list(db: Database) -> None:
    seed_tenants(db)
    tenancy_config.set_config_value(db, ACTOR, "billing.payment_terms_days", "45")
    rows = tenancy_config.effective_config_all(db, "ACME")
    assert len(rows) == len(CONFIG_KEYS)
    assert [r["key"] for r in rows] == sorted(CONFIG_KEYS)
    stored = tenancy_config_reports.list_config_values(db)
    assert [(s["tenant_code"], s["config_key"], s["value_text"]) for s in stored] == [
        ("", "billing.payment_terms_days", "45")
    ]


def test_validate_stored_config_catches_import_damage(db: Database) -> None:
    seed_tenants(db)
    tenancy_config.set_config_value(db, ACTOR, "billing.minimum_charge", "12.50")
    assert tenancy_config_reports.validate_stored_config(db) == []
    # Raw inserts: the domain refuses all three shapes below.
    db.execute(
        "INSERT INTO tenant_config_values (tenant_id, config_key, value_text, updated_by,"
        " updated_at) VALUES (0, 'billing.unknown', '1', 'sam', '2027-01-01T00:00:00+00:00')"
    )
    db.execute(
        "INSERT INTO tenant_config_values (tenant_id, config_key, value_text, updated_by,"
        " updated_at) VALUES (999, 'billing.payment_terms_days', '30', 'sam',"
        " '2027-01-01T00:00:00+00:00')"
    )
    problems = tenancy_config_reports.validate_stored_config(db)
    assert [(p["key"], p["problem"]) for p in problems] == [
        ("billing.unknown", "unknown config key"),
        ("billing.payment_terms_days", "tenant no longer exists"),
    ]


def test_config_resolution_property(db: Database) -> None:
    """Seeded property: tenant wins, else global, else default, always."""
    rng = random.Random(20261224)
    seed_tenants(db)
    spec = get_config_key("inventory.low_stock_threshold")
    for _ in range(40):
        global_value = rng.choice([None, rng.randint(0, 100)])
        tenant_value = rng.choice([None, rng.randint(0, 100)])
        with db.write():
            db.execute("DELETE FROM tenant_config_values WHERE config_key = ?", (spec.key,))
        if global_value is not None:
            tenancy_config.set_config_value(db, ACTOR, spec.key, str(global_value))
        if tenant_value is not None:
            tenancy_config.set_config_value(
                db, ACTOR, spec.key, str(tenant_value), tenant_code="ACME"
            )
        result = tenancy_config.effective_config(db, spec.key, "ACME")
        if tenant_value is not None:
            assert (result["value"], result["source"]) == (tenant_value, "tenant")
        elif global_value is not None:
            assert (result["value"], result["source"]) == (global_value, "global")
        else:
            assert (result["value"], result["source"]) == (10, "default")


# --- feature flags --------------------------------------------------------


def test_flag_lifecycle(db: Database) -> None:
    flag = tenancy_flags.add_flag(db, ACTOR, "new-flow", "New flow", rollout_percent=25)
    assert flag["base_enabled"] == 0
    assert flag["status"] == "active"
    with pytest.raises(ConflictError, match="already exists"):
        tenancy_flags.add_flag(db, ACTOR, "new-flow", "Again")
    with pytest.raises(ValidationError, match="rollout percent"):
        tenancy_flags.add_flag(db, ACTOR, "other", "Other", rollout_percent=101)
    updated = tenancy_flags.update_flag(db, ACTOR, "new-flow", base_enabled=True)
    assert updated["base_enabled"] == 1
    assert updated["rollout_percent"] == 25
    with pytest.raises(StateError, match="nothing to update"):
        tenancy_flags.update_flag(db, ACTOR, "new-flow")


def test_flag_evaluation_master_switch_and_rollout(db: Database) -> None:
    tenancy_flags.add_flag(db, ACTOR, "new-flow", "New flow", rollout_percent=100)
    result = tenancy_flags.evaluate_flag(db, "new-flow")
    assert (result["enabled"], result["reason"]) == (False, "master switch off")
    tenancy_flags.update_flag(db, ACTOR, "new-flow", base_enabled=True)
    result = tenancy_flags.evaluate_flag(db, "new-flow")
    assert (result["enabled"], result["reason"]) == (True, "inside rollout")
    tenancy_flags.update_flag(db, ACTOR, "new-flow", rollout_percent=0)
    result = tenancy_flags.evaluate_flag(db, "new-flow")
    assert (result["enabled"], result["reason"]) == (False, "outside rollout")


def test_flag_tenant_override_wins(db: Database) -> None:
    seed_tenants(db)
    tenancy_flags.add_flag(db, ACTOR, "new-flow", "New flow")
    result = tenancy_flags.set_flag_override(db, ACTOR, "new-flow", "ACME", "on")
    assert (result["enabled"], result["reason"]) == (True, "tenant override on")
    assert tenancy_flags.evaluate_flag(db, "new-flow", "BETA")["enabled"] is False
    tenancy_flags.update_flag(db, ACTOR, "new-flow", base_enabled=True, rollout_percent=100)
    result = tenancy_flags.set_flag_override(db, ACTOR, "new-flow", "ACME", "off")
    assert (result["enabled"], result["reason"]) == (False, "tenant override off")
    result = tenancy_flags.clear_flag_override(db, ACTOR, "new-flow", "ACME")
    assert (result["enabled"], result["reason"]) == (True, "inside rollout")
    with pytest.raises(NotFoundError, match="no override"):
        tenancy_flags.clear_flag_override(db, ACTOR, "new-flow", "ACME")


def test_flag_rollout_is_deterministic_and_monotonic(db: Database) -> None:
    """Seeded property: raising rollout only ever adds subjects."""
    seed_tenants(db)
    tenancy_flags.add_flag(db, ACTOR, "rollout", "Rollout", base_enabled=True, rollout_percent=0)
    subjects = [f"subject-{index}" for index in range(60)]
    enabled_at: dict[int, set[str]] = {}
    for percent in (0, 10, 25, 50, 75, 100):
        tenancy_flags.update_flag(db, ACTOR, "rollout", rollout_percent=percent)
        enabled_at[percent] = {
            subject
            for subject in subjects
            if tenancy_flags.evaluate_flag(db, "rollout", "ACME", subject)["enabled"]
        }
    assert enabled_at[0] == set()
    assert enabled_at[100] == set(subjects)
    percents = sorted(enabled_at)
    for lower, higher in itertools.pairwise(percents):
        assert enabled_at[lower] <= enabled_at[higher]
    # Same subject, same bucket, every call.
    bucket = tenancy_flags.rollout_bucket("rollout", "ACME", "subject-7")
    assert bucket == tenancy_flags.rollout_bucket("rollout", "ACME", "subject-7")
    assert 0 <= bucket <= 99


def test_retired_flag_is_off_and_frozen(db: Database) -> None:
    seed_tenants(db)
    tenancy_flags.add_flag(db, ACTOR, "old-flow", "Old", base_enabled=True, rollout_percent=100)
    tenancy_flags.set_flag_override(db, ACTOR, "old-flow", "ACME", "on")
    tenancy_flags.retire_flag(db, ACTOR, "old-flow", reason="shipped")
    result = tenancy_flags.evaluate_flag(db, "old-flow", "ACME")
    assert (result["enabled"], result["reason"]) == (False, "retired")
    with pytest.raises(StateError, match="is retired"):
        tenancy_flags.update_flag(db, ACTOR, "old-flow", rollout_percent=50)
    with pytest.raises(StateError, match="is retired"):
        tenancy_flags.set_flag_override(db, ACTOR, "old-flow", "BETA", "on")
    with pytest.raises(StateError, match="already retired"):
        tenancy_flags.retire_flag(db, ACTOR, "old-flow")


def test_flag_matrix_history_and_overrides(db: Database) -> None:
    seed_tenants(db)
    tenancy_flags.add_flag(db, ACTOR, "new-flow", "New", base_enabled=True, rollout_percent=100)
    tenancy_flags.set_flag_override(db, ACTOR, "new-flow", "BETA", "off", reason="not ready")
    matrix = tenancy_flag_reports.flag_matrix(db, "new-flow")
    assert [(row["tenant_code"], row["enabled"]) for row in matrix] == [
        ("", True),
        ("ACME", True),
        ("BETA", False),
    ]
    overrides = tenancy_flag_reports.list_flag_overrides(db, code="new-flow")
    assert [(o["tenant_code"], o["state"]) for o in overrides] == [("BETA", "off")]
    history = tenancy_flag_reports.flag_history(db, code="new-flow")
    assert [h["action"] for h in history] == ["override", "create"]
    assert history[0]["reason"] == "not ready"
    assert history[0]["tenant_code"] == "BETA"
