"""Plugin registry: manifest sandbox rules, lifecycle, hooks."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import ACTOR
from linenloop import plugin_hooks, plugins
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.platform_common import (
    confined_path,
    parse_json_object,
    redact_document,
    version_satisfies,
)
from linenloop.plugin_transforms import apply_transform, validate_transform


def manifest(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "code": "tidy-names",
        "name": "Tidy Names",
        "version": "1.0.0",
        "api_version": "1.2.0",
        "publisher": "Acme Ops",
        "capabilities": ["transform_records", "read_customers"],
        "permissions": ["records:transform", "customers:read"],
        "hooks": [
            {
                "name": "clean-customer",
                "event": "customer.created",
                "transform": "trim_fields",
                "params": {"fields": ["name", "email"]},
            }
        ],
    }
    document.update(overrides)
    return document


def enabled(db: Database, **overrides: Any) -> None:
    plugins.register_plugin(db, ACTOR, manifest(**overrides))
    plugins.set_plugin_status(db, ACTOR, "tidy-names", "enabled")


def test_register_stores_canonical_manifest_and_hash(db: Database) -> None:
    row = plugins.register_plugin(db, ACTOR, manifest())
    assert row["status"] == "registered"
    assert row["version"] == "1.0.0"
    assert len(str(row["manifest_sha256"])) == 64
    stored = json.loads(str(row["manifest"]))
    assert stored["capabilities"] == ["transform_records", "read_customers"]
    assert json.loads(str(row["hooks"]))[0]["name"] == "clean-customer"
    events = plugin_hooks.list_plugin_events(db, "tidy-names")
    assert [(e["action"], e["to_status"]) for e in events] == [("register", "registered")]


def test_register_duplicate_code_conflicts(db: Database) -> None:
    plugins.register_plugin(db, ACTOR, manifest())
    with pytest.raises(ConflictError, match="plugin code already exists"):
        plugins.register_plugin(db, ACTOR, manifest())


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"capabilities": ["filesystem"]}, "never granted"),
        ({"permissions": ["network"]}, "never granted"),
        ({"capabilities": ["teleport"]}, "unknown"),
        ({"permissions": ["records:transform"]}, "requires permission customers:read"),
        ({"capabilities": [], "permissions": []}, "hooks require"),
        ({"entrypoint": "evil:main"}, "refused"),
        ({"command": "rm -rf /"}, "refused"),
        ({"url": "https://example.com/plugin.py"}, "refused"),
        ({"surprise": True}, "unknown key"),
        ({"version": "1.0"}, "MAJOR.MINOR.PATCH"),
        ({"name": "  "}, "must not be blank"),
        (
            {
                "hooks": [
                    {
                        "name": "h",
                        "event": "nope",
                        "transform": "trim_fields",
                        "params": {"fields": ["x"]},
                    }
                ]
            },
            "unknown event",
        ),
        (
            {
                "hooks": [
                    {
                        "name": "h",
                        "event": "customer.created",
                        "transform": "run_shell",
                        "params": {},
                    }
                ]
            },
            "unknown transform",
        ),
    ],
)
def test_manifest_sandbox_refusals(db: Database, overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        plugins.register_plugin(db, ACTOR, manifest(**overrides))
    assert plugins.list_plugins(db) == []


def test_api_and_linenloop_compatibility(db: Database) -> None:
    with pytest.raises(ValidationError, match=r"platform API 2\.0\.0"):
        plugins.register_plugin(db, ACTOR, manifest(api_version="2.0.0"))
    with pytest.raises(ValidationError, match=r"platform API 1\.9\.0"):
        plugins.register_plugin(db, ACTOR, manifest(api_version="1.9.0"))
    with pytest.raises(ValidationError, match=r"requires linenloop >=99\.0\.0"):
        plugins.register_plugin(db, ACTOR, manifest(requires=">=99.0.0"))
    row = plugins.register_plugin(
        db, ACTOR, manifest(api_version="1.0.0", requires=">=0.20.0,<2.0.0")
    )
    assert row["api_version"] == "1.0.0"


def test_version_satisfies_comparators() -> None:
    assert version_satisfies("0.33.0", ">=0.27.0,<1.0.0")
    assert version_satisfies("1.0.0", "==1.0.0")
    assert not version_satisfies("1.0.0", ">1.0.0")
    with pytest.raises(ValidationError, match="not supported"):
        version_satisfies("1.0.0", "~=1.0")


def test_lifecycle_transitions_and_terminal_retire(db: Database) -> None:
    plugins.register_plugin(db, ACTOR, manifest())
    with pytest.raises(StateError, match="cannot move from registered to disabled"):
        plugins.set_plugin_status(db, ACTOR, "tidy-names", "disabled")
    enabled_row = plugins.set_plugin_status(db, ACTOR, "tidy-names", "enabled")
    assert enabled_row["enabled_at"]
    with pytest.raises(StateError, match="already enabled"):
        plugins.set_plugin_status(db, ACTOR, "tidy-names", "enabled")
    plugins.set_plugin_status(db, ACTOR, "tidy-names", "disabled", "maintenance")
    plugins.set_plugin_status(db, ACTOR, "tidy-names", "retired")
    with pytest.raises(StateError, match="cannot move from retired"):
        plugins.set_plugin_status(db, ACTOR, "tidy-names", "enabled")
    actions = [e["action"] for e in plugin_hooks.list_plugin_events(db, "tidy-names")]
    assert actions == ["register", "enabled", "disabled", "retired"]


def test_update_requires_newer_version_and_disabled(db: Database) -> None:
    enabled(db)
    with pytest.raises(StateError, match="disable it before"):
        plugins.update_plugin(db, ACTOR, manifest(version="2.0.0"))
    plugins.set_plugin_status(db, ACTOR, "tidy-names", "disabled")
    with pytest.raises(ValidationError, match="does not exceed"):
        plugins.update_plugin(db, ACTOR, manifest(version="1.0.0"))
    row = plugins.update_plugin(db, ACTOR, manifest(version="1.1.0", name="Tidy 2"))
    assert (row["version"], row["name"], row["status"]) == ("1.1.0", "Tidy 2", "disabled")


def test_plugin_can_requires_enabled_and_declared(db: Database) -> None:
    plugins.register_plugin(db, ACTOR, manifest())
    assert not plugin_hooks.plugin_can(db, "tidy-names", "transform_records")
    plugins.set_plugin_status(db, ACTOR, "tidy-names", "enabled")
    assert plugin_hooks.plugin_can(db, "tidy-names", "read_customers")
    assert not plugin_hooks.plugin_can(db, "tidy-names", "read_invoices")
    with pytest.raises(ValidationError, match="unknown capability"):
        plugin_hooks.plugin_can(db, "tidy-names", "root")
    with pytest.raises(NotFoundError, match="no such plugin"):
        plugins.get_plugin(db, "NOPE")


def test_hook_apply_records_run_and_output(db: Database) -> None:
    enabled(db)
    result = plugin_hooks.apply_plugin_hook(
        db,
        ACTOR,
        "tidy-names",
        "clean-customer",
        {"name": "  Harbour ", "email": " jo@example.com ", "code": "HTL-01"},
    )
    assert result["output"] == {"name": "Harbour", "email": "jo@example.com", "code": "HTL-01"}
    runs = plugin_hooks.list_hook_runs(db, "tidy-names")
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"
    assert json.loads(str(runs[0]["output"]))["name"] == "Harbour"


def test_hook_refused_for_disabled_unknown_and_nested(db: Database) -> None:
    plugins.register_plugin(db, ACTOR, manifest())
    with pytest.raises(StateError, match="enable it first"):
        plugin_hooks.apply_plugin_hook(db, ACTOR, "tidy-names", "clean-customer", {})
    plugins.set_plugin_status(db, ACTOR, "tidy-names", "enabled")
    with pytest.raises(ValidationError, match="declares no hook"):
        plugin_hooks.apply_plugin_hook(db, ACTOR, "tidy-names", "nope", {})
    with pytest.raises(ValidationError, match="must be a scalar"):
        plugin_hooks.apply_plugin_hook(
            db, ACTOR, "tidy-names", "clean-customer", {"name": {"x": 1}}
        )
    assert plugin_hooks.list_hook_runs(db, "tidy-names") == []


def test_hook_refusal_is_recorded(db: Database) -> None:
    enabled(
        db,
        hooks=[
            {
                "name": "rename",
                "event": "customer.created",
                "transform": "rename_field",
                "params": {"from": "old_code", "to": "code"},
            }
        ],
    )
    with pytest.raises(ValidationError, match="would overwrite"):
        plugin_hooks.apply_plugin_hook(
            db, ACTOR, "tidy-names", "rename", {"old_code": "A", "code": "B"}
        )
    runs = plugin_hooks.list_hook_runs(db, "tidy-names")
    assert [(r["status"], "overwrite" in str(r["error"])) for r in runs] == [("refused", True)]


@pytest.mark.parametrize(
    "transform, params, record, expected",
    [
        ("lower_fields", {"fields": ["email"]}, {"email": "JO@X.COM"}, {"email": "jo@x.com"}),
        ("upper_fields", {"fields": ["code"]}, {"code": "htl-01"}, {"code": "HTL-01"}),
        (
            "redact_fields",
            {"fields": ["phone"]},
            {"phone": "123", "code": "A"},
            {"phone": "[redacted]", "code": "A"},
        ),
        ("drop_fields", {"fields": ["notes"]}, {"notes": "x", "code": "A"}, {"code": "A"}),
        (
            "default_field",
            {"field": "kind", "value": "hotel"},
            {"code": "A"},
            {"code": "A", "kind": "hotel"},
        ),
        ("default_field", {"field": "kind", "value": "hotel"}, {"kind": "spa"}, {"kind": "spa"}),
        ("clamp_int", {"field": "par", "minimum": 0, "maximum": 100}, {"par": 250}, {"par": 100}),
        ("prefix_field", {"field": "code", "prefix": "HTL-"}, {"code": "01"}, {"code": "HTL-01"}),
        ("suffix_field", {"field": "code", "suffix": "-Q"}, {"code": "SHT"}, {"code": "SHT-Q"}),
        ("trim_fields", {"fields": ["absent"]}, {"code": "A"}, {"code": "A"}),
    ],
)
def test_transform_catalogue(
    transform: str,
    params: dict[str, Any],
    record: dict[str, Any],
    expected: dict[str, Any],
) -> None:
    original = dict(record)
    assert apply_transform(transform, params, record) == expected
    assert record == original  # input is never mutated


@pytest.mark.parametrize(
    "transform, params, message",
    [
        ("clamp_int", {"field": "par", "minimum": 10, "maximum": 1}, "must not exceed"),
        ("rename_field", {"from": "a", "to": "a"}, "must differ"),
        ("trim_fields", {"fields": ["a", "a"]}, "twice"),
        ("trim_fields", {"fields": ["a; DROP"]}, "plain field name"),
        ("prefix_field", {"field": "code", "prefix": "x" * 65}, "at most 64"),
        ("default_field", {"field": "price", "value": 1.5}, "must not be a float"),
        ("trim_fields", {"fields": ["a"], "extra": 1}, "unknown key"),
    ],
)
def test_transform_param_refusals(transform: str, params: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        validate_transform(transform, params)


def test_register_from_file_with_base_confinement(db: Database, tmp_path: Path) -> None:
    inside = tmp_path / "manifest.json"
    inside.write_text(json.dumps(manifest()), encoding="utf-8")
    row = plugins.register_plugin_file(db, ACTOR, "manifest.json", tmp_path)
    assert row["code"] == "tidy-names"
    with pytest.raises(ValidationError, match="escapes its base"):
        plugins.register_plugin_file(db, ACTOR, "../manifest.json", tmp_path)
    with pytest.raises(ValidationError, match="escapes its base"):
        confined_path("/etc/passwd", tmp_path, "manifest")


def test_parse_json_refuses_duplicates_and_oversize() -> None:
    with pytest.raises(ValidationError, match="duplicate JSON key"):
        parse_json_object('{"a": 1, "a": 2}', "document")
    with pytest.raises(ValidationError, match="larger than"):
        parse_json_object('{"a": "' + "x" * 100 + '"}', "document", max_bytes=50)
    with pytest.raises(ValidationError, match="must be a JSON object"):
        parse_json_object("[1, 2]", "document")


def test_redact_document_by_key_and_shape() -> None:
    document = {
        "api_key": "abc123",
        "contact_email": "jo@example.com",
        "note": "mail jo@example.com or Bearer abcdefgh12345678",
        "count": 42,
        "nested": [{"password": "hunter2", "status": "ok"}],
    }
    redacted, count = redact_document(document)
    assert redacted["api_key"] == "[redacted]"
    assert redacted["contact_email"] == "[redacted]"
    assert "jo@example.com" not in redacted["note"]
    assert "abcdefgh12345678" not in redacted["note"]
    assert redacted["count"] == 42
    assert redacted["nested"][0] == {"password": "[redacted]", "status": "ok"}
    assert count == 5


def test_platform_common_file_and_version_edges(tmp_path: Path) -> None:
    from linenloop.errors import EnvironmentError_
    from linenloop.platform_common import (
        parse_version,
        read_bounded_text,
        write_bounded_text,
    )

    with pytest.raises(EnvironmentError_, match="base directory does not exist"):
        confined_path("x.json", tmp_path / "missing", "manifest")
    with pytest.raises(EnvironmentError_, match="cannot read"):
        read_bounded_text("nope.json", "manifest", tmp_path)
    written = write_bounded_text("out.json", "{}", "document", tmp_path)
    assert written.read_text(encoding="utf-8") == "{}"
    write_bounded_text("out.json", '{"a": 1}', "document", tmp_path, force=True)
    with pytest.raises(ValidationError, match="MAJOR"):
        parse_version("1.0.0-rc1")
    deep = '{"a": ' * 20 + "1" + "}" * 20
    with pytest.raises(ValidationError, match="nests deeper"):
        parse_json_object(deep, "document")
