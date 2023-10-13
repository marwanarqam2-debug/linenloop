"""Tenancy CLI groups end to end, plus health and export wiring."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_customer
from linenloop import (
    tenancy,
    tenancy_config,
    tenancy_config_reports,
    tenancy_flags,
    tenancy_locales,
    tenancy_members,
    tenancy_themes,
)
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health import health_report
from linenloop.health_tenancy import tenancy_health_checks
from linenloop.migrations import MIGRATIONS
from linenloop.portability import export_snapshot, import_snapshot
from linenloop.sites import add_site


def test_schema_and_export_versions(db: Database) -> None:
    # Tenancy landed at schema v29; later rounds append after it.
    assert MIGRATIONS[-1][0] >= 29
    assert 29 in [version for version, _ in MIGRATIONS]
    assert EXPORT_VERSION >= 26
    for table in (
        "document_themes",
        "locale_profiles",
        "tenants",
        "tenant_members",
        "tenant_config_values",
        "tenant_config_history",
        "feature_flags",
        "tenant_flag_overrides",
        "tenant_flag_history",
    ):
        assert table in TABLES
    # Parents before children for FK-safe import.
    order = list(TABLES)
    assert order.index("document_themes") < order.index("tenants")
    assert order.index("tenants") < order.index("tenant_members")
    assert order.index("feature_flags") < order.index("tenant_flag_overrides")


def test_tenant_group(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme Linen")
    cli.ok("tenant", "add", "--code", "BETA", "--name", "Beta", "--kind", "franchise")
    cli.add_customer()
    cli.ok("tenant", "assign", "--tenant", "ACME", "--kind", "customer", "--ref", "HTL-01")
    assert cli("tenant", "owner", "--kind", "customer", "--ref", "HTL-01") == 0
    assert "tenant_code=ACME" in capsys.readouterr().out
    assert cli("tenant", "isolation") == 0
    assert cli("tenant", "unassigned") == 0
    cli.ok("tenant", "list")
    assert "BETA" in capsys.readouterr().out
    cli.ok("tenant", "show", "ACME")
    cli.ok("tenant", "summary", "ACME")
    cli.ok("tenant", "overview")
    cli.ok("tenant", "members", "--tenant", "ACME")
    # Closing with members is unusable input, exit 2.
    assert cli("tenant", "close", "ACME") == 2
    cli.ok("tenant", "unassign", "--kind", "customer", "--ref", "HTL-01")
    assert cli("tenant", "owner", "--kind", "customer", "--ref", "HTL-01") == 1
    assert cli("tenant", "unassigned", "--kind", "customer") == 1
    cli.ok("tenant", "close", "ACME")
    assert cli("tenant", "activate", "ACME") == 2


def test_tenant_isolation_exit_codes(cli: Cli) -> None:
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme")
    cli.ok("tenant", "add", "--code", "BETA", "--name", "Beta")
    cli.add_customer()
    cli.add_site()
    cli.ok("tenant", "assign", "--tenant", "ACME", "--kind", "customer", "--ref", "HTL-01")
    # Assigning the site elsewhere answers but exits 1: a crossing now exists.
    assert (
        cli("tenant", "assign", "--tenant", "BETA", "--kind", "site", "--ref", "HTL-01/north") == 1
    )
    assert cli("tenant", "isolation") == 1
    assert cli("tenant", "isolation", "--tenant", "ACME") == 1
    assert (
        cli(
            "tenant",
            "check-pair",
            "--kind-a",
            "customer",
            "--ref-a",
            "HTL-01",
            "--kind-b",
            "site",
            "--ref-b",
            "HTL-01/north",
        )
        == 1
    )
    cli.ok("tenant", "reassign", "--tenant", "ACME", "--kind", "site", "--ref", "HTL-01/north")
    assert cli("tenant", "isolation") == 0
    # Strict assignment refuses the crossing outright, exit 2.
    cli.add_customer("GYM-01", "Gym")
    cli.ok("tenant", "assign", "--tenant", "BETA", "--kind", "customer", "--ref", "GYM-01")
    assert (
        cli(
            "tenant",
            "assign",
            "--tenant",
            "ACME",
            "--kind",
            "customer",
            "--ref",
            "GYM-01",
            "--strict",
        )
        == 2
    )


def test_tenant_mutations_need_actor(cli: Cli) -> None:
    assert cli("tenant", "add", "--code", "ACME", "--name", "Acme", actor=None) == 2
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme")
    assert cli("tenant", "suspend", "ACME", actor=None) == 2
    # Reads need no actor.
    assert cli("tenant", "list", actor=None) == 0


def test_tenant_config_group(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme")
    cli.ok("tenant-config", "keys")
    assert "billing.payment_terms_days" in capsys.readouterr().out
    cli.ok("tenant-config", "set", "billing.payment_terms_days", "--value", "45")
    cli.ok(
        "tenant-config",
        "set",
        "billing.payment_terms_days",
        "--value",
        "14",
        "--tenant",
        "ACME",
        "--reason",
        "pilot terms",
    )
    cli.ok("tenant-config", "show", "billing.payment_terms_days", "--tenant", "ACME")
    out = capsys.readouterr().out
    assert "value=14" in out and "source=tenant" in out
    assert cli("tenant-config", "diff", "--tenant", "ACME") == 1
    cli.ok("tenant-config", "effective", "--tenant", "ACME")
    cli.ok("tenant-config", "list")
    cli.ok("tenant-config", "history", "--key", "billing.payment_terms_days")
    assert "pilot terms" in capsys.readouterr().out
    cli.ok("tenant-config", "snapshot", "--tenant", "ACME")
    cli.ok("tenant-config", "unset", "billing.payment_terms_days", "--tenant", "ACME")
    assert cli("tenant-config", "diff", "--tenant", "ACME") == 0
    # Bad values and unknown keys are exit 2, never partial writes.
    assert cli("tenant-config", "set", "billing.payment_terms_days", "--value", "999") == 2
    assert cli("tenant-config", "set", "nope.key", "--value", "1") == 2
    assert cli("tenant-config", "show", "billing.payment_terms_days", "--tenant", "NOPE") == 2


def test_tenant_config_flags(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme")
    cli.ok("tenant-config", "flag-add", "--code", "new-flow", "--name", "New flow")
    assert cli("tenant-config", "flag-eval", "new-flow") == 1
    cli.ok("tenant-config", "flag-override", "new-flow", "--tenant", "ACME", "--state", "on")
    assert cli("tenant-config", "flag-eval", "new-flow", "--tenant", "ACME") == 0
    assert "tenant override on" in capsys.readouterr().out
    assert cli("tenant-config", "flag-matrix", "new-flow") == 1
    cli.ok("tenant-config", "flag-update", "new-flow", "--enabled", "--rollout", "100")
    assert cli("tenant-config", "flag-eval", "new-flow") == 0
    cli.ok("tenant-config", "flags")
    cli.ok("tenant-config", "flag-show", "new-flow")
    cli.ok("tenant-config", "flag-overrides", "--code", "new-flow")
    cli.ok("tenant-config", "flag-history", "--code", "new-flow")
    cli.ok("tenant-config", "flag-clear", "new-flow", "--tenant", "ACME")
    cli.ok("tenant-config", "flag-retire", "new-flow")
    assert cli("tenant-config", "flag-eval", "new-flow") == 1
    assert cli("tenant-config", "flag-update", "new-flow", "--rollout", "50") == 2
    assert cli("tenant-config", "flag-update", "new-flow", "--enabled", "--disabled") == 2


def test_theme_group(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme")
    cli.ok(
        "theme",
        "add",
        "--code",
        "ACME-TH",
        "--name",
        "Acme",
        "--logo-text",
        "Acme Linen",
        "--footer-text",
        "Thank you",
    )
    assert cli("theme", "usage") == 1
    cli.ok("theme", "assign", "--tenant", "ACME", "--code", "ACME-TH")
    assert cli("theme", "usage") == 0
    cli.ok("theme", "preview", "--tenant", "ACME")
    out = capsys.readouterr().out
    assert "Acme Linen" in out and "Thank you" in out
    cli.ok("theme", "list")
    cli.ok("theme", "show", "ACME-TH")
    cli.ok("theme", "update", "ACME-TH", "--accent-colour", "#005577")
    assert cli("theme", "retire", "ACME-TH") == 2
    cli.ok("theme", "unassign", "--tenant", "ACME")
    cli.ok("theme", "retire", "ACME-TH")
    cli.ok("theme", "activate", "ACME-TH")
    assert cli("theme", "add", "--code", "BAD", "--name", "Bad", "--text-colour", "#cccccc") == 2


def test_locale_group(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("tenant", "add", "--code", "ACME", "--name", "Acme")
    cli.ok(
        "locale",
        "add",
        "--code",
        "EU",
        "--name",
        "Euro",
        "--date-pattern",
        "DD.MM.YYYY",
        "--grouping-separator",
        ".",
        "--decimal-separator",
        ",",
        "--week-start",
        "mon",
        "--timezone-name",
        "Europe/Berlin",
    )
    cli.ok("locale", "preview", "--code", "EU")
    out = capsys.readouterr().out
    assert "date=05.01.2027" in out
    assert "money=USD 1.234,56" in out
    assert cli("locale", "usage") == 1
    cli.ok("locale", "assign", "--tenant", "ACME", "--code", "EU")
    assert cli("locale", "usage") == 0
    cli.ok("locale", "preview", "--tenant", "ACME", "--cents", "500")
    assert "money=USD 5,00" in capsys.readouterr().out
    cli.ok("locale", "list")
    cli.ok("locale", "show", "EU")
    cli.ok("locale", "update", "EU", "--week-start", "sun")
    cli.ok("locale", "unassign", "--tenant", "ACME")
    cli.ok("locale", "retire", "EU")
    cli.ok("locale", "activate", "EU")
    assert (
        cli(
            "locale",
            "add",
            "--code",
            "BAD",
            "--name",
            "Bad",
            "--grouping-separator",
            ".",
            "--decimal-separator",
            ".",
        )
        == 2
    )


def test_health_checks_clean_when_empty(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = tenancy_health_checks(db, tables)
    assert checks
    assert all(check["status"] == "ok" for check in checks)
    assert tenancy_health_checks(db, set()) == []


def test_health_checks_flag_crossing(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    tenancy.add_tenant(db, ACTOR, "BETA", "Beta")
    make_customer(db)
    add_site(db, ACTOR, "HTL-01", "north", "North")
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_members.assign_entity(db, ACTOR, "BETA", "site", "HTL-01/north")
    report = health_report(db)
    by_name = {check["name"]: check for check in report["checks"]}
    assert by_name["tenancy_isolation"]["status"] == "fail"
    assert "1 cross-tenant" in by_name["tenancy_isolation"]["detail"]
    assert by_name["tenancy_config_values"]["status"] == "ok"
    assert report["counts"]["tenants"] == 2


def test_export_round_trip_carries_tenancy(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")
    make_customer(db)
    tenancy_members.assign_entity(db, ACTOR, "ACME", "customer", "HTL-01")
    tenancy_themes.add_theme(db, ACTOR, "ACME-TH", "Acme", logo_text="Acme")
    tenancy_themes.assign_theme(db, ACTOR, "ACME", "ACME-TH")
    tenancy_locales.add_locale(db, ACTOR, "EU", "Euro")
    tenancy_locales.assign_locale(db, ACTOR, "ACME", "EU")
    tenancy_config.set_config_value(
        db, ACTOR, "billing.payment_terms_days", "14", tenant_code="ACME"
    )
    tenancy_flags.add_flag(db, ACTOR, "new-flow", "New")
    tenancy_flags.set_flag_override(db, ACTOR, "new-flow", "ACME", "on")
    snapshot = export_snapshot(db)
    assert snapshot["version"] == 34
    assert len(snapshot["tenants"]) == 1
    assert len(snapshot["tenant_members"]) == 1
    fresh = Database(":memory:")
    try:
        fresh.migrate()
        import_snapshot(fresh, ACTOR, snapshot)
        assert tenancy.get_tenant(fresh, "ACME")["theme_code"] == "ACME-TH"
        assert tenancy_members.tenant_of(fresh, "customer", "HTL-01") == "ACME"
        effective = tenancy_config.effective_config(fresh, "billing.payment_terms_days", "ACME")
        assert effective["value"] == 14
        assert tenancy_flags.evaluate_flag(fresh, "new-flow", "ACME")["enabled"] is True
        assert len(tenancy_config_reports.config_history(fresh)) == 1
    finally:
        fresh.close()
